"""Select and acknowledge the shared iaia event head without performing delivery."""

from dataclasses import dataclass

from psycopg import Connection, sql
from psycopg.pq import TransactionStatus
from psycopg.types.json import Jsonb

# The existing publisher image loads these same codecs as flat modules.
if __package__:
    from . import availability_wire, joint_reference_wire, lifecycle_wire, official_hold_wire, official_wire, replacement_wire, wire
else:
    import availability_wire
    import joint_reference_wire
    import lifecycle_wire
    import official_hold_wire
    import official_wire
    import replacement_wire
    import wire


_TABLES = {
    availability_wire.VERSION:('dentro_iaia_official_availability_outbox',availability_wire.validate_envelope),
    lifecycle_wire.VERSION:('dentro_iaia_official_act_outbox',lifecycle_wire.validate_envelope),
    wire.VERSION:('dentro_iaia_transfer_outbox',wire.validate_envelope),
    official_wire.VERSION:('dentro_iaia_official_outbox',official_wire.validate_envelope),
    official_hold_wire.VERSION:('dentro_iaia_official_withdrawal',official_hold_wire.validate_envelope),
    replacement_wire.VERSION:('dentro_iaia_replacement_outbox',replacement_wire.validate_envelope),
    official_wire.MULTIPAGE_VERSION:('dentro_iaia_daily_edition_outbox',official_wire.validate_multipage_envelope),
    joint_reference_wire.VERSION:('dentro_iaia_joint_reference_outbox',joint_reference_wire.validate_envelope),
}
_OPTIONAL_VERSIONS = (availability_wire.VERSION, lifecycle_wire.VERSION, replacement_wire.VERSION,
                      official_wire.MULTIPAGE_VERSION, joint_reference_wire.VERSION)
_RECEIPT = {**wire.ACK,'schema_version':('enum',*_TABLES,official_wire.AREA_FREE_VERSION)}


def _rows_query(versions):
    return sql.SQL(' UNION ALL ').join(sql.SQL('''
        SELECT {},message_id,
            CASE WHEN octet_length(envelope::text)<=131072 THEN envelope END,envelope_digest,
            ack IS NOT NULL,CASE WHEN octet_length(ack::text)<=4096 THEN ack END,acknowledged_at IS NOT NULL
        FROM {} WHERE sequence=%s''').format(sql.Literal(version),sql.Identifier('public',_TABLES[version][0]))
        for version in versions)


_OPTIONAL_RELATIONS = sql.SQL('SELECT {}').format(sql.SQL(', ').join(
    sql.SQL('to_regclass({}) IS NOT NULL').format(sql.Literal(f'public.{_TABLES[version][0]}'))
    for version in _OPTIONAL_VERSIONS))


class DeliveryHeld(ValueError):
    """An inconsistent lane or receipt must leave the durable delivery floor unchanged."""


@dataclass(frozen=True)
class _Entry:
    message: dict
    checksum: str
    ack: dict | None


def _boundary(connection):
    if not isinstance(connection,Connection) or connection.info.transaction_status != TransactionStatus.IDLE:
        raise ValueError('Idle PostgreSQL connection required')
    if (connection.info.dbname,connection.info.user) != ('dentro_iaia','dentro_iaia_app'):
        raise ValueError('iaia application authority required')


def _lock_lane(connection):
    connection.execute('SET TRANSACTION ISOLATION LEVEL READ COMMITTED')
    row = connection.execute('''SELECT acknowledged_through,allocated FROM public.dentro_iaia_transfer_lane
        WHERE stream='iaia-events' FOR UPDATE''').fetchone()
    if row is None:
        return 0,0
    floor,allocated = row
    if not 0<=floor<=allocated<=wire.MAX_INTEGER:
        raise DeliveryHeld('invalid_lane_bounds')
    return floor,allocated


def _bind_receipt(receipt, entry):
    wire.check(receipt,_RECEIPT)
    expected = {key:entry.message[key] for key in ('schema_version','message_id','stream','sequence')}
    expected.update(receiver=entry.message['audience'],envelope_digest=entry.checksum)
    if any(receipt[key]!=value for key,value in expected.items()):
        raise DeliveryHeld('receipt_mismatch')


def _entry(connection, sequence):
    present = connection.execute(_OPTIONAL_RELATIONS).fetchone()
    absent = {version for version, exists in zip(_OPTIONAL_VERSIONS, present, strict=True) if not exists}
    versions = [version for version in _TABLES if version not in absent]
    rows = connection.execute(_rows_query(versions), (sequence,) * len(versions)).fetchall()
    if len(rows)!=1:
        raise DeliveryHeld('duplicate_sequence' if rows else 'missing_sequence')
    version,message_id,message,checksum,saved,ack,stamped = rows[0]
    validate = _TABLES[version][1]
    if (version == official_wire.VERSION and type(message) is dict
            and message.get('schema_version') == official_wire.AREA_FREE_VERSION):
        # Both exact reference codecs use the same physical outbox and acknowledgment row.
        version,validate = official_wire.AREA_FREE_VERSION,official_wire.validate_area_free_envelope
    try:
        validate(message)
    except wire.ContractError as error:
        raise DeliveryHeld('invalid_stored_envelope') from error
    if (message['schema_version']!=version or message['message_id']!=str(message_id) or message['sequence']!=sequence
            or message['kind'] not in ('catalog_revision','private_ready','command_status')
            or (message['subject'],message['audience'],message['stream']) != ('iaia-transfer','vps-transfer','iaia-events')
            or (version==official_wire.VERSION and message['payload']['variant']!='reference')
            or len(wire.canonical(message))>wire.MAX_WIRE_BYTES or wire.digest(message)!=checksum):
        raise DeliveryHeld('stored_envelope_mismatch')
    entry = _Entry(message,checksum,ack)
    if saved!=stamped or saved!=(ack is not None):
        raise DeliveryHeld('invalid_saved_ack')
    if saved:
        try:
            _bind_receipt(ack,entry)
        except (DeliveryHeld,wire.ContractError) as error:
            raise DeliveryHeld('invalid_saved_ack') from error
    return entry


def _advance(connection, old, new):
    changed = connection.execute('''UPDATE public.dentro_iaia_transfer_lane SET acknowledged_through=%s
        WHERE stream='iaia-events' AND acknowledged_through=%s AND allocated>=%s''',(new,old,new)).rowcount
    if changed!=1:
        raise DeliveryHeld('lane_floor_changed')


def read_delivery_head(connection):
    """Read only floor+1, releasing the lane before any transport attempt."""
    _boundary(connection)
    with connection.transaction():
        floor,allocated = _lock_lane(connection)
        result = {'acknowledged_through':floor,'allocated':allocated}
        if floor==allocated:
            return {**result,'status':'empty'}
        sequence = floor+1
        try:
            entry = _entry(connection,sequence)
        except DeliveryHeld as error:
            return {**result,'status':'held','sequence':sequence,'reason':str(error)}
        if entry.ack is not None:
            reason = ('legacy_ack_pending_adoption' if entry.message['schema_version']==wire.VERSION
                      else 'official_ack_without_floor')
            return {**result,'status':'held','sequence':sequence,'reason':reason}
        return {**result,'status':'ready','sequence':sequence,'message':entry.message,'envelope_digest':entry.checksum}


def commit_verified_ack(connection, receipt):
    """Commit one transport-authenticated exact receipt and its contiguous floor in a short transaction."""
    _boundary(connection)
    wire.check(receipt,_RECEIPT)
    sequence = receipt['sequence']
    with connection.transaction():
        floor,allocated = _lock_lane(connection)
        if sequence>allocated or sequence>floor+1:
            raise DeliveryHeld('receipt_not_at_head')
        entry = _entry(connection,sequence)
        _bind_receipt(receipt,entry)
        if sequence<=floor:
            if entry.ack!=receipt:
                raise DeliveryHeld('ack_conflict')
            return {'status':'duplicate','acknowledged_through':floor,'sequence':sequence}
        if entry.ack is not None:
            raise DeliveryHeld('head_ack_already_recorded')
        version = entry.message['schema_version']
        if version == official_wire.AREA_FREE_VERSION:
            version = official_wire.VERSION
        table = sql.Identifier('public',_TABLES[version][0])
        changed = connection.execute(sql.SQL('''UPDATE {} SET ack=%s,acknowledged_at=clock_timestamp()
            WHERE sequence=%s AND message_id=%s AND envelope_digest=%s AND ack IS NULL AND acknowledged_at IS NULL''')
            .format(table),(Jsonb(receipt),sequence,entry.message['message_id'],entry.checksum)).rowcount
        if changed!=1:
            raise DeliveryHeld('head_ack_changed')
        _advance(connection,floor,sequence)
    return {'status':'acknowledged','acknowledged_through':sequence,'sequence':sequence}


def adopt_legacy_ack_prefix(connection, limit=32):
    """Advance over at most 32 already recorded, exactly linked legacy ACKs from the head."""
    _boundary(connection)
    if type(limit) is not int or not 1<=limit<=32:
        raise ValueError('Legacy ACK adoption limit must be between 1 and 32')
    with connection.transaction():
        start,allocated = _lock_lane(connection)
        floor,reason = start,'limit_reached'
        for _ in range(min(limit,allocated-start)):
            try:
                entry = _entry(connection,floor+1)
            except DeliveryHeld as error:
                reason = str(error)
                break
            if entry.message['schema_version']!=wire.VERSION or entry.ack is None:
                reason = 'official_head' if entry.message['schema_version']!=wire.VERSION else 'pending_head'
                break
            floor += 1
        if floor!=start:
            _advance(connection,start,floor)
        return {'acknowledged_through':floor,'adopted':floor-start,'reason':'empty' if floor==allocated else reason}
