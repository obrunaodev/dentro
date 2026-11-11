"""Restore literal table-cell pipes escaped by Docling's Markdown serializer."""
import copy
import hashlib


def restore_cell_literals(page):
    """Use retained cell text to reverse generated escapes, without decoding literal HTML."""
    if not isinstance(page,dict) or type(page.get('page')) is not int or not isinstance(page.get('text'),str):
        raise ValueError('Invalid layout cell page')
    if not isinstance(page.get('layout',{}),dict):raise ValueError('Invalid layout metadata')
    result=copy.deepcopy(page)
    tables=page.get('layout',{}).get('tables',[])
    if not isinstance(tables,list) or len(tables)>1000 or any(not isinstance(table,dict) for table in tables):raise ValueError('Invalid layout table evidence')
    replacements={}
    literal_cells=[]
    for table in tables:
        provenance=table.get('prov')
        if not isinstance(provenance,list) or not provenance or any(not isinstance(proof,dict) or proof.get('page_no')!=page['page'] for proof in provenance):continue
        cells=table.get('data',{}).get('table_cells',[])
        if not isinstance(cells,list) or len(cells)>20000 or any(not isinstance(cell,dict) for cell in cells):raise ValueError('Layout cells exceed extraction bound')
        for cell in cells:
            text=cell.get('text')
            if not isinstance(text,str) or len(text)>10000:continue
            literal=text.replace('\n',' ')
            literal_cells.append(literal)
            if '|' not in literal:continue
            replacements[literal.replace('|','&#124;')]=literal
    for escaped,literal in list(replacements.items()):
        if any(escaped in cell for cell in literal_cells if cell!=literal):
            replacements.pop(escaped)
            result['layout_literal_issue']='ambiguous_generated_escape'
    lines=[]
    for line in result['text'].splitlines():
        if line.strip().startswith('|') and line.rstrip().endswith('|'):
            for escaped,literal in sorted(replacements.items(),key=lambda pair:len(pair[0]),reverse=True):
                line=line.replace(escaped,literal)
        lines.append(line)
    text='\n'.join(lines)
    if text!=page['text']:
        result['text']=text
        result['layout_literal_evidence']={'method':'docling_cell_pipe_escape','original_text_sha256':hashlib.sha256(page['text'].encode()).hexdigest()}
    return result
