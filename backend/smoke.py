"""Run only against an isolated local database. Creates synthetic test accounts."""
from pathlib import Path
import os, secrets, sys, httpx
base = 'http://127.0.0.1:' + (sys.argv[1] if len(sys.argv)>1 else '8001')
c = httpx.Client(base_url=base, timeout=240, trust_env=False)
def req(method,path,**kw):
    r=c.request(method,'/api/'+path,**kw)
    print(method,path,r.status_code,flush=True)
    if not r.is_success: print(r.text[:400])
    r.raise_for_status()
    return r.json()
def account():
    name='analyst'+secrets.token_hex(5)
    login=dict(email=name+'@example.com',password='Fin!231a'+secrets.token_hex(6))
    payload = dict(username=name, **login)
    if os.getenv('SMOKE_INVITE'):
        assert c.post('/api/auth/register', json=payload).status_code == 403
        payload['invite_code'] = os.environ['SMOKE_INVITE']
    req('POST','auth/register',json=payload)
    token=req('POST','auth/login',json=login)['access_token']
    c.headers['Authorization']='Bearer '+token
    return token
assert req('GET','health')['status']=='healthy'
token=account()
p=Path(__file__).parent/'tests/data/meridian_financials_FY2024.xlsx'
doc=req('POST','documents/upload',files={'file':(p.name,p.read_bytes())})
print(doc)
assert doc['status'].lower() not in ('error','failed')
question="What is Meridian's total revenue in FY2024?"
a=req('POST','chat/query',json={'query':question})
print('Sources',len(a['citations']),a['answer'][:110])
assert a['citations']
req('GET','analytics/')
hist = req('GET','analytics/historical')
assert hist[0]['ratios']['equity_multiplier']['value_rounded']==5.6
assert len(hist[0]['ratios'])==10
follow=req('POST','chat/query',json={'query':'And what about its debt?', 'conversation_id':a['conversation_id']})
assert follow['conversation_id']==a['conversation_id'] and follow['citations']
entity=hist[0]['entity_name']
params={'entity_name':entity,'period':'FY2024','metric':'revenue'}
assert req('GET','analytics/evidence',params=params)['value']>0
assert req('GET','analytics/evidence',params=dict(params,metric='profit_margin'))['value']==0.8
account()
assert not req('GET','analytics/entities')
assert not req('GET','analytics/historical',params={'entity_name':entity})
assert c.get('/api/analytics/evidence',params=params).status_code==404
assert c.get('/api/analytics/export-pdf',params={'entity_name':entity}).status_code==404
assert not req('GET','documents/')['documents']
assert not req('POST','chat/query',json={'query':question})['citations']
c.headers['Authorization']='Bearer '+token
for decision in ('APPROVED','NEEDS_REVISION','REJECTED'):
    wf=req('POST','workflows/start',json=dict(query='Analyze liquidity, solvency, financial risks and debt covenant compliance',entity_name='Meridian Technologies',period_labels=['FY2024'],document_ids=[doc['id']]))
    id=wf['id']
    print('Workflow',id,wf['status'])
    queue=[f for f in req('GET','workflows/approvals') if f['workflow_id']==id]
    assert queue
    if decision == "APPROVED" and os.getenv("SMOKE_RESTART") == "1":
        input("Restart the isolated service, then press Enter: ")
        assert req("POST", "chat/query", json={"query": question, "document_ids": [doc["id"]]})["citations"]
        assert len([f for f in req("GET","workflows/approvals") if f["workflow_id"] == id]) == len(queue)
    for f in queue:
        path='approvals/'+f['approval_id']+'/action'
        req('POST',path,json=dict(action=decision,reviewer_notes='Local integration check'))
    assert c.post('/api/'+path,json=dict(action=decision)).status_code==400
    wf=req('GET','workflows/'+id)
    print('Final',wf['status'])
    assert wf['status']==('completed' if decision=='APPROVED' else decision.lower())
    pdf=c.get('/api/reports/'+id+'/pdf')
    html=c.get('/api/reports/'+id+'/download')
    if decision=='APPROVED':
        print('Exports',pdf.status_code,html.status_code,len(pdf.content),len(html.content))
        assert pdf.content.startswith(b'%PDF') and html.is_success and 'Equity Multiplier' in html.text
    else: assert pdf.status_code==html.status_code==404
reqdoc=p.with_name('meridian_income_FY2023.csv')
prior=req('POST','documents/upload',files={'file':(reqdoc.name,reqdoc.read_bytes())})
assert prior['status']=='completed'
wf=req('POST','workflows/start',json=dict(query='Compare multi-year financial risk and compliance',entity_name=entity,period_labels=['FY2024','FY2023'],document_ids=[doc['id'],prior['id']]))
analysis=next(f for f in wf['state_data']['findings'] if f['finding_type']=='analysis')
assert analysis['trends']['revenue']['change_pct']==13.64
assert c.delete('/api/documents/'+prior['id']).status_code==204
print('Integration passed')

