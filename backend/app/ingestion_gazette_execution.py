"""Keep native extraction and PDF metadata under one physical execution receipt."""
import json
import sys

from .document_quality import POLICY_VERSION
from .ingestion_controlled_process import run_controlled_process
from .ingestion_gazette_link_cache import cached_link_pages, metadata_packet
from .ingestion_pdf import _page_result, archived_pdf_path
from .ingestion_page_packets import decode_page_packets
from .pdf_text import ExtractionError


class GazetteExecution:
    def __init__(self,repo,job,turn,pinned,annex,stage):
        self.repo,self.job,self.turn,self.pinned=repo,job,turn,pinned
        self.annex,self.stage,self.receipt=annex,stage,None
        self.first,self.count=pinned['first'],pinned['count']
        if annex:
            with repo.connection() as db:
                meta=db.execute('SELECT total_pages FROM ingestion_pdf_metadata WHERE digest=? AND policy_version=?',
                                (pinned['digest'],POLICY_VERSION)).fetchone()
            if meta is not None:
                self.count=min(self.count,meta['total_pages']-self.first+1)
        self.links=cached_link_pages(repo,pinned['digest'],self.first,self.count) if annex else {}

    def _command(self,path,native):
        return [sys.executable,'-m','app.ingestion_gazette_batch',path,self.pinned['digest'],
                str(self.first),str(self.count),json.dumps(native)]

    def _execute(self,command,metadata):
        if self.receipt is not None:
            raise ExtractionError('Gazette turn cannot launch a second physical process')
        result=run_controlled_process(self.repo,self.job,self.turn,command)
        self.receipt=result['receipt']
        if self.receipt['reason'] not in ('finished','deadline'):
            raise ExtractionError('CPU turn cannot checkpoint pages: '+self.receipt['reason'])
        if metadata:
            try:
                links,output=metadata_packet(result['output'],self.pinned['digest'],self.first,self.count)
            except (ValueError,TypeError,KeyError) as error:
                raise ExtractionError('Supervised PDF metadata packet is incomplete or invalid') from error
            self.links.update(links)
            result={**result,'output':output}
        return result

    def read_native(self,path,first,count,timeout):
        """Extract missing native pages, including uncached metadata in the same child."""
        if first<self.first or first+count>self.pinned['first']+self.pinned['count']:
            raise ExtractionError('Gazette extraction exceeds its admitted page range')
        metadata=self.annex and any(number not in self.links for number in range(self.first,self.first+self.count))
        command=self._command(path,[first,count]) if metadata else [sys.executable,'-m','app.ingestion_cpu',path,
            'native' if self.stage=='inspection' else self.stage,str(first),str(count)]
        result=self._execute(command,metadata)
        packets=decode_page_packets(result['output'],result['complete'])
        batch=_page_result(packets,not result['complete'])
        if packets[0]['first_page']!=first or len(batch['pages'])>count:
            raise ExtractionError('Gazette CPU turn returned another page batch')
        return batch

    def read_metadata(self,document,pages):
        """Scan metadata-only cache misses under the existing admitted CPU turn."""
        if any(page['page'] not in self.links for page in pages):
            result=self._execute(self._command(archived_pdf_path(document),[]),True)
            if not result['complete'] or self.receipt['reason']!='finished':
                raise ExtractionError('PDF metadata scan did not finish')
        if any(page['page'] not in self.links for page in pages):
            raise ExtractionError('PDF metadata scan missed an indexed page')
        return {page['page']:self.links[page['page']] for page in pages}
