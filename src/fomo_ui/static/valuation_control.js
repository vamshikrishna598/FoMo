const valuationControlTabs=[
  'Control Overview','Independent Price Verification','Market Data Quality',
  'Valuation Reconciliation','Model Validation','Valuation Adjustments',
  'Exception Management','Fair Value Hierarchy','Audit & Reporting'
];
const valuationLab={
  tab:0,portfolios:[],portfolioId:'demo',cases:[],caseId:1,result:null,
  marks:null,loading:false,error:'',history:[],allResults:null,
  selectedTrade:null,modelValidation:null,linkedPnl:[],requestId:0
};

async function showValuationControl(){
  if(!$('valuationControl'))return;
  if(!valuationLab.portfolios.length||!valuationLab.cases.length){
    await loadValuationConfiguration();
  }else renderValuationControl();
}
async function loadValuationConfiguration(){
  try{
    const [portfolios,cases]=await Promise.all([
      fetch('/api/valuation-control/portfolios').then(vcJson),
      fetch('/api/valuation-control/demo/cases').then(vcJson)
    ]);
    valuationLab.portfolios=portfolios;valuationLab.cases=cases.cases||[];
    if(valuationLab.portfolioId!=='demo'&&!portfolios.some(x=>x.portfolio_id===valuationLab.portfolioId))
      valuationLab.portfolioId='demo';
  }catch(error){valuationLab.error=error.message}
  renderValuationControl();
}
function renderValuationControl(){
  const r=valuationLab.result?.run||{};
  $('valuationControl').innerHTML=
    '<div class="row title"><div><small>Portfolio intelligence / Independent valuation</small>'+
    '<h1>Valuation Control</h1></div><div class="toolbar">'+
    '<span class="warn-small">'+(r.metadata?.demo_case?'SYNTHETIC IPV CHALLENGE':'Portfolio control run')+'</span>'+
    '<button onclick="loadVcDemo()">Load Demo</button>'+
    '<button onclick="runAllVcDemo()">Run All 25</button>'+
    '<button onclick="revealVcFinding()" '+(!valuationLab.result?'disabled':'')+'>Reveal Finding</button>'+
    '<button onclick="resetVcDemo()">Reset</button>'+
    '<button onclick="saveVcRun()" '+(!valuationLab.result?'disabled':'')+'>Save Run</button></div></div>'+
    '<section><div class="vc-toolbar">'+
    '<label>Portfolio<select id="vcPortfolio"></select></label>'+
    '<label>Demo case<select id="vcCase"></select></label>'+
    '<button class="primary" onclick="runVcControl()">Run control</button>'+
    '<button onclick="importVcMarks()">Import marks</button>'+
    '<button onclick="downloadVcTemplate(\'desk\')">Desk CSV</button>'+
    '<button onclick="downloadVcTemplate(\'broker\')">Broker CSV</button></div>'+
    '<small class="note">Educational configurable controls. Imported observations are never manufactured; unavailable independent evidence cannot pass.</small></section>'+
    '<nav>'+valuationControlTabs.map((name,index)=>
      '<button class="'+(valuationLab.tab===index?'on':'')+'" onclick="selectVcTab('+index+')">'+name+'</button>').join('')+
    '</nav><div id="vcContent">'+
    (valuationLab.loading?'<section class="loading">Running independent portfolio controls…</section>':
      valuationLab.error?'<section class="error">'+escapeHtml(valuationLab.error)+'</section>':renderVcContent())+
    '</div>';
  $('vcPortfolio').innerHTML=valuationLab.portfolios.map(x=>
    '<option value="'+escapeHtml(x.portfolio_id)+'" '+(x.portfolio_id===valuationLab.portfolioId?'selected':'')+'>'+
    escapeHtml(x.name)+' · '+fmt(x.open_trade_count||0,0)+' trades</option>').join('')+
    '<option value="demo" '+(valuationLab.portfolioId==='demo'?'selected':'')+'>FoMo Equity Derivatives IPV Challenge</option>';
  $('vcPortfolio').onchange=()=>{valuationLab.portfolioId=$('vcPortfolio').value;valuationLab.result=null;valuationLab.error='';renderValuationControl()};
  $('vcCase').innerHTML=valuationLab.cases.map(x=>
    '<option value="'+x.id+'" '+(x.id===valuationLab.caseId?'selected':'')+'>'+x.id+'. '+escapeHtml(x.name)+'</option>').join('');
  $('vcCase').onchange=()=>valuationLab.caseId=+$('vcCase').value;
  drawVcCharts();
}
function selectVcTab(index){valuationLab.tab=index;renderValuationControl()}
async function vcJson(response){
  let data={};
  try{data=await response.json()}catch(_){throw Error('Valuation Control returned an invalid response.')}
  if(!response.ok)throw Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg).join(' · '):(data.detail||'Valuation Control request failed.'));
  return data;
}
async function loadVcDemo(){valuationLab.portfolioId='demo';await runVcControl()}
async function resetVcDemo(){
  valuationLab.result=null;valuationLab.allResults=null;valuationLab.error='';
  valuationLab.caseId=1;valuationLab.tab=0;valuationLab.marks=null;
  renderValuationControl();
}
async function runVcControl(){
  const id=++valuationLab.requestId;
  valuationLab.loading=true;valuationLab.error='';valuationLab.modelValidation=null;renderValuationControl();
  try{
    let data;
    if(valuationLab.portfolioId==='demo'){
      data=await vcJson(await fetch('/api/valuation-control/demo/'+valuationLab.caseId,{method:'POST'}));
    }else{
      data=await vcJson(await fetch('/api/valuation-control/portfolios/'+encodeURIComponent(valuationLab.portfolioId)+'/run',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({marks:valuationLab.marks||[]})
      }));
    }
    if(id===valuationLab.requestId)valuationLab.result=data;
  }catch(error){if(id===valuationLab.requestId)valuationLab.error=error.message}
  finally{if(id===valuationLab.requestId){valuationLab.loading=false;renderValuationControl()}}
}
async function runAllVcDemo(){
  valuationLab.loading=true;valuationLab.error='';renderValuationControl();
  try{
    const data=await vcJson(await fetch('/api/valuation-control/demo/run-all',{method:'POST'}));
    valuationLab.allResults=data.cases||[];valuationLab.result=valuationLab.allResults[0]||null;
    valuationLab.portfolioId='demo';valuationLab.caseId=1;
  }catch(error){valuationLab.error=error.message}
  valuationLab.loading=false;renderValuationControl();
}
async function revealVcFinding(){
  if(!valuationLab.result)return;
  const caseId=valuationLab.result.run?.metadata?.demo_case||valuationLab.caseId;
  valuationLab.result=await vcJson(await fetch('/api/valuation-control/demo/'+caseId+'?reveal=true',{method:'POST'}));
  renderValuationControl();
}
async function importVcMarks(){
  if(valuationLab.portfolioId==='demo'){alert('Select a saved portfolio before importing independent marks.');return}
  const input=document.createElement('input');input.type='file';input.accept='.csv,.json';
  input.onchange=async()=>{
    const file=input.files[0];if(!file)return;
    const format=file.name.toLowerCase().endsWith('.csv')?'csv':'json';
    try{
      valuationLab.marks=await vcJson(await fetch('/api/valuation-control/portfolios/'+
        encodeURIComponent(valuationLab.portfolioId)+'/marks/import?format='+format,{
          method:'POST',headers:{'Content-Type':format==='csv'?'text/csv':'application/json'},body:await file.text()
        }));
      alert('Validated '+valuationLab.marks.length+' independent mark(s). Run control to apply them.');
    }catch(error){valuationLab.error=error.message;renderValuationControl()}
  };
  input.click();
}
function downloadVcTemplate(kind){window.location='/api/valuation-control/templates/'+kind}
async function saveVcRun(){
  if(!valuationLab.result)return;
  const saved=await vcJson(await fetch('/api/valuation-control/runs',{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(valuationLab.result)
  }));
  valuationLab.result=saved;
  valuationLab.result.run.exceptions=(await vcJson(await fetch(
    '/api/valuation-control/runs/'+encodeURIComponent(saved.run.run_id)+'/exceptions'
  ))).exceptions;
  renderValuationControl();
  alert('Immutable Valuation Control run saved.');
}
function renderVcContent(){
  if(!valuationLab.result)return '<section class="risk-empty"><h2>Portfolio independent price verification</h2>'+
    '<p>Load the 25-case offline IPV Challenge or run a saved portfolio. Missing reference prices remain unavailable.</p>'+
    '<button class="primary" onclick="loadVcDemo()">Load 25-case Challenge</button></section>';
  const renderers=[
    renderVcOverview,renderVcIpv,renderVcQuality,renderVcReconciliation,
    renderVcModel,renderVcAdjustments,renderVcExceptions,renderVcHierarchy,renderVcAudit
  ];
  return renderers[valuationLab.tab](valuationLab.result.run,valuationLab.result);
}
function vcStatus(value){const s=String(value||'UNAVAILABLE').toLowerCase();return '<span class="vc-status '+s+'">'+escapeHtml(value||'UNAVAILABLE')+'</span>'}
function vcMetrics(r){
  const rows=r.results||[];
  return riskMetrics([
    ['Desk valuation',riskMoney(r.desk_value),'Signed position value'],
    ['Independent valuation',riskMoney(r.independent_value),'Complete verified coverage required'],
    ['Net discrepancy',riskMoney(r.net_discrepancy),'Independent − desk'],
    ['Gross discrepancy',riskMoney(r.gross_discrepancy),'Trade-level absolute differences']
  ])+riskMetrics([
    ['Verified coverage',fmt((r.verified_coverage_by_count||0)*100,1)+'%','By trade count'],
    ['Coverage by value',r.verified_coverage_by_value==null?'—':fmt(r.verified_coverage_by_value*100,1)+'%','Desk absolute value'],
    ['Missing marks',fmt(r.missing_marks||0,0),'Cannot pass'],
    ['Control status',vcStatus(r.status),'Configurable educational policy']
  ]);
}
function renderVcOverview(r){
  const rows=r.results||[];
  return vcMetrics(r)+'<div class="vc-grid"><section class="night"><h2>Discrepancy by instrument</h2><div id="vcOverviewPlot" class="vc-plot"></div></section>'+
    '<section class="night"><h2>Largest valuation breaks</h2><div id="vcBreakPlot" class="vc-plot"></div></section>'+
    riskTable('Product coverage',['Instrument','Trades','Net difference','Gross difference','Status'],Object.entries(rows.reduce((a,x)=>{
      (a[x.instrument]??={count:0,net:0,gross:0,statuses:[]});a[x.instrument].count++;a[x.instrument].net+=+x.signed_difference||0;a[x.instrument].gross+=+x.absolute_difference||0;a[x.instrument].statuses.push(x.status);return a
    },{})).map(([k,v])=>[k,fmt(v.count,0),riskMoney(v.net),riskMoney(v.gross),vcStatus(v.statuses.includes('FAIL')?'FAIL':v.statuses.includes('REVIEW')?'REVIEW':v.statuses.includes('UNAVAILABLE')?'UNAVAILABLE':'PASS')]))+
    '<section><h2>Control limitations</h2><ul>'+((r.limitations||[]).map(x=>'<li>'+escapeHtml(x)+'</li>').join(''))+'</ul>'+
    (valuationLab.result.expected_finding?'<details open><summary>Expected finding revealed</summary><p>'+escapeHtml(valuationLab.result.expected_finding.description)+'</p></details>':'')+
    (valuationLab.result.raw_inputs?'<details><summary>Independent demo input inspection</summary><pre>'+escapeHtml(JSON.stringify(valuationLab.result.raw_inputs,null,2))+'</pre></details>':'')+
    (valuationLab.allResults?'<small class="note">Run All: '+valuationLab.allResults.length+' / 25 cases completed.</small>':'')+
    '</section></div>';
}
function renderVcIpv(r){
  const rows=r.results||[];
  return vcMetrics(r)+
    riskTable('Trade-level independent price verification',['Trade / instrument','Side / quantity','Desk price','Independent','Bid / ask','Unit diff','Position diff','Tolerance / source','Status'],
      rows.map(x=>[
        '<button class="text" onclick="investigateVcTrade(\''+escapeHtml(x.trade_id)+'\')">'+escapeHtml(x.trade_id)+'</button><br><span class="vc-badge">'+escapeHtml(x.instrument)+'</span>',
        (x.signed_quantity>0?'Long':'Short')+' '+fmt(Math.abs(x.signed_quantity),0),
        fmt(x.desk_unit_price,4),x.independent_unit_price==null?'—':fmt(x.independent_unit_price,4),
        (x.raw_marks||[])[0]?.bid==null?'—':fmt(x.raw_marks[0].bid,4)+' / '+fmt(x.raw_marks[0].ask,4),
        riskMoney(x.unit_price_difference),riskMoney(x.signed_difference),
        escapeHtml(x.policy_id)+'<br>'+escapeHtml(x.independence),vcStatus(x.status)
      ]),'Status is assessed from the selected policy rule. The raw marks remain available for source-level review.')+
    '<div class="vc-grid"><section class="night"><h2>Desk versus independent</h2><div id="vcScatterPlot" class="vc-plot"></div></section>'+
    '<section><h2>Selected trade source evidence</h2>'+vcTradeEvidence(r,valuationLab.selectedTrade)+'</section></div>';
}
function investigateVcTrade(id){valuationLab.selectedTrade=id;valuationLab.tab=1;renderValuationControl()}
function vcTradeEvidence(r,id){
  const row=(r.results||[]).find(x=>x.trade_id===id);
  if(!row)return '<p class="muted">Select a trade to inspect its raw independent marks.</p>';
  return riskTable('Raw reference marks',['Source','Type','Price','Independence','Quality','Observation'],
    (row.raw_marks||[]).map(m=>[m.source_id,m.source_type,fmt(m.price??m.mid,4),m.independence,fmt(m.source_quality,2),dateText(m.observation_timestamp)]))+
    '<pre>'+escapeHtml(JSON.stringify({rule:row.rule,inside_spread:row.inside_spread,dispersion:row.mark_dispersion},null,2))+'</pre>';
}
function renderVcQuality(r){
  const issues=r.market_quality||[];
  return vcMetrics(r)+riskTable('Market input quality',['Issue','Ticker','Severity','Affected trades','Impact basis','Measured sensitivity','Remediation'],
    issues.map(x=>[escapeHtml(x.code),escapeHtml(x.ticker),escapeHtml(x.severity),escapeHtml((x.affected_trades||[]).join(', ')),
      escapeHtml(x.impact_basis),x.estimated_valuation_sensitivity==null?'Unmeasured':riskMoney(x.estimated_valuation_sensitivity),
      escapeHtml(x.remediation)]),'No monetary impact is invented for qualitative market-data warnings.')+
    '<section><h2>Control source lineage</h2><p>Market inputs originate from the frozen portfolio engine snapshot context. Mark imports retain source ID, quality, timestamps, convention, independence and calibration lineage.</p></section>';
}
function renderVcReconciliation(r){
  const rows=r.results||[],recs=r.reconciliations||[];
  return vcMetrics(r)+riskTable('Observed endpoint reconciliation',['Trade','Desk endpoint','Independent endpoint','Observed difference','Model reconstruction'],
    rows.map(x=>[x.trade_id,riskMoney(x.desk_position_value),riskMoney(x.independent_position_value),
      riskMoney(x.signed_difference),recs.length?'Available':'Not run']))+
    '<section class="night"><h2>Desk to independent observed waterfall</h2><div id="vcWaterfallPlot" class="vc-plot"></div></section>'+
    '<section><h2>Reconciliation controls</h2><p>Factor transitions and reverse-order/Shapley allocations are available as on-demand backend primitives. No balancing entry is inserted; unexplained observed differences remain visible.</p></section>';
}
function renderVcModel(r){
  const rows=r.results||[];
  if(valuationLab.modelValidation)return riskTable('Phase 2 independent model validation',['Trade','Benchmark','Result','Status','Error'],
    valuationLab.modelValidation.results.map(x=>[x.trade_id,x.reference||x.name||'Benchmark',riskMoney(x.calculated??x.value),x.status,fmt(x.error,8)]));
  return vcMetrics(r)+riskTable('Model and benchmark availability',['Trade','Pricing configuration','Reference status','Action'],
    rows.map(x=>[x.trade_id,escapeHtml(x.instrument),'Phase 2 fast validation catalogue available',
      '<button onclick="runVcModelValidation(\''+escapeHtml(x.trade_id)+'\')">Run validation</button>']))+
    '<section><h2>Model risk versus numerical error</h2><p>Validation results come from the existing Phase 2 framework. Identical engine calls with shared inputs are internal consistency checks, not independent benchmarks.</p></section>';
}
async function runVcModelValidation(tradeId){
  try{
    valuationLab.modelValidation=valuationLab.portfolioId==='demo'
      ?await vcJson(await fetch('/api/validation/run',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({
          instrument:(valuationLab.result.run.results||[]).find(x=>x.trade_id===tradeId)?.instrument,
          fast_only:true
        })
      }))
      :await vcJson(await fetch('/api/valuation-control/portfolios/'+
        encodeURIComponent(valuationLab.portfolioId)+'/trades/'+encodeURIComponent(tradeId)+'/validation'));
    renderValuationControl();
  }catch(error){valuationLab.error=error.message;renderValuationControl()}
}
function renderVcAdjustments(r){
  const rows=r.adjustments||[];
  return vcMetrics(r)+riskTable('Indicative valuation adjustments',['Category','Method','Amount','Review status','Limitations'],
    rows.map(x=>[x.category,x.methodology,riskMoney(x.monetary_amount),x.review_status,escapeHtml((x.limitations||[]).join(' '))]),
    'Proposed scenario adjustments are not automatically summed into an approved reserve.')+
    '<section class="night"><h2>Adjustment waterfall</h2><div id="vcAdjustmentPlot" class="vc-plot"></div></section>';
}
function renderVcExceptions(r){
  const exceptions=r.exceptions||[];
  return riskMetrics([
    ['Open exceptions',fmt(exceptions.filter(x=>x.status==='OPEN').length,0),'Detected control breaks'],
    ['Material exceptions',fmt(r.material_exceptions||0,0),'Educational $5,000 threshold'],
    ['Total exception impact',riskMoney(exceptions.reduce((a,x)=>a+(+x.monetary_impact||0),0)),'Signed impact where measurable'],
    ['P&L linkage','Available','Shared state model; linked exceptions are fetched by portfolio']
  ])+riskTable('Investigation queue',['Exception','Trade','Severity','Impact','Status','Evidence'],
    exceptions.map(x=>[x.description||x.payload?.description,x.trade_id||'Portfolio',x.severity||x.payload?.severity,
      riskMoney(x.monetary_impact??x.payload?.monetary_impact),vcStatus(x.status)+
      ' <button onclick="transitionVcException(\''+escapeHtml(x.exception_id)+'\',\'UNDER_REVIEW\')">Review</button>'+
      ' <button onclick="transitionVcException(\''+escapeHtml(x.exception_id)+'\',\'ACCEPTED_WITH_JUSTIFICATION\')">Accept</button>',
      escapeHtml(JSON.stringify(x.supporting_evidence||x.payload?.supporting_evidence||{}))]),'Exception resolution never overwrites the original discrepancy.')+
    '<section><div class="row"><h2>Linked P&L exceptions</h2><button onclick="loadVcLinkedPnl()">Refresh</button></div>'+
    (valuationLab.linkedPnl.length?'<table><tr><th>Run</th><th>Trade</th><th>Status</th><th>Category</th></tr>'+
      valuationLab.linkedPnl.map(x=>'<tr><td>'+escapeHtml(x.run_id)+'</td><td>'+escapeHtml(x.trade_id||'Portfolio')+
      '</td><td>'+vcStatus(x.status)+'</td><td>'+escapeHtml(x.payload?.category||x.payload?.description||'P&L')+'</td></tr>').join('')+'</table>':
      '<p class="muted">No linked P&L exceptions loaded for this portfolio.</p>')+
    '</section><section><h2>Workflow</h2><p>OPEN → ASSIGNED → UNDER_REVIEW / ESCALATED → RESOLVED or ACCEPTED_WITH_JUSTIFICATION. Justification is required for terminal acceptance.</p></section>';
}
async function loadVcLinkedPnl(){
  if(valuationLab.portfolioId==='demo'){valuationLab.linkedPnl=[];renderValuationControl();return}
  valuationLab.linkedPnl=(await vcJson(await fetch(
    '/api/valuation-control/portfolios/'+encodeURIComponent(valuationLab.portfolioId)+'/pnl-exceptions'
  ))).exceptions||[];
  renderValuationControl();
}
async function transitionVcException(exceptionId,status){
  if(!valuationLab.result.run.exceptions?.[0]?.payload){
    valuationLab.result=await vcJson(await fetch('/api/valuation-control/runs',{
      method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(valuationLab.result)
    }));
    const stored=await vcJson(await fetch('/api/valuation-control/runs/'+
      encodeURIComponent(valuationLab.result.run.run_id)+'/exceptions'));
    valuationLab.result.run.exceptions=stored.exceptions;
    exceptionId=stored.exceptions.find(x=>x.exception_id===exceptionId)?.exception_id||
      stored.exceptions[0]?.exception_id;
  }
  const justification=status==='UNDER_REVIEW'
    ?'Assigned for independent valuation investigation.'
    :prompt('Document why this valuation exception is accepted.');
  if(!justification)return;
  await vcJson(await fetch('/api/valuation-control/exceptions/'+encodeURIComponent(exceptionId)+'/transition',{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
      status,justification,reviewer:'local-reviewer'
    })
  }));
  valuationLab.result.run.exceptions=(await vcJson(await fetch('/api/valuation-control/runs/'+
    encodeURIComponent(valuationLab.result.run.run_id)+'/exceptions'))).exceptions;
  renderValuationControl();
}
function renderVcHierarchy(r){
  const rows=r.hierarchy||[];
  return vcMetrics(r)+riskTable('Educational fair value observability',['Trade','Suggested class','Identical quote','Unobservable inputs','Override'],
    rows.map(x=>[x.trade_id,x.suggested_classification,x.evidence?.identical_quoted_instrument?'Observed':'Not observed',
      escapeHtml((x.significant_unobservable_inputs||[]).join(', ')||'None'),x.reviewer_override||'—']),
    'Educational observability assessment only; not formal accounting compliance or a certified classification.')+
    '<section class="night"><h2>Gross exposure by indicative class</h2><div id="vcHierarchyPlot" class="vc-plot"></div></section>';
}
function renderVcAudit(r){
  return vcMetrics(r)+riskTable('Run manifest',['Field','Value'],[
    ['Run ID',r.run_id],['Input hash',r.input_hash],['Created',dateText(r.created_at)],
    ['Valuation time',dateText(r.valuation_timestamp)],['Portfolio',r.portfolio_id],['Currency',r.currency],
    ['Limitations',escapeHtml((r.limitations||[]).join(' '))]
  ])+riskTable('Reports',['Format','Status'],['json','csv','xlsx','pdf'].map(f=>[
    f.toUpperCase(),'<button onclick="downloadVcReport(\''+f+'\')">Download</button>'
  ]))+'<section><div class="row"><h2>Saved control runs</h2><button onclick="loadVcHistory()">Refresh</button></div>'+
    riskTable('History',['Run ID','Portfolio','Created','Status','Net','Gross'],valuationLab.history.map(x=>[
      x.run?.run_id,x.run?.portfolio_id,dateText(x.run?.created_at),vcStatus(x.run?.status),
      riskMoney(x.run?.net_discrepancy),riskMoney(x.run?.gross_discrepancy)
    ]))+'</section>';
}
async function loadVcHistory(){valuationLab.history=(await vcJson(await fetch('/api/valuation-control/runs'))).runs||[];renderValuationControl()}
function downloadVcReport(format){
  if(!valuationLab.result?.run?.run_id)return alert('Save the run first.');
  window.location='/api/valuation-control/runs/'+encodeURIComponent(valuationLab.result.run.run_id)+'/export?format='+format;
}
function drawVcCharts(){
  const r=valuationLab.result?.run;if(!r||typeof Plotly==='undefined')return;
  const rows=r.results||[];
  if($('vcOverviewPlot') && rows.length && r.gross_discrepancy===0 &&
     rows.every(x=>x.signed_difference===0)){
    for(const id of ['vcOverviewPlot','vcBreakPlot']){
      const node=$(id);
      node.classList.add('empty');
      node.textContent=id==='vcOverviewPlot'?'All verified marks match the desk.':'No valuation breaks to rank.';
    }
    return;
  }
  if($('vcOverviewPlot')){
    const groups={};rows.forEach(x=>{groups[x.instrument]=(groups[x.instrument]||0)+Math.abs(+x.signed_difference||0)});
    Plotly.react($('vcOverviewPlot'),[{type:'bar',x:Object.keys(groups),y:Object.values(groups),marker:{color:'#56e6c4'}}],riskPlotLayout(),riskPlotOptions());
  }
  if($('vcBreakPlot')){
    const sorted=[...rows].sort((a,b)=>(+b.absolute_difference||0)-(+a.absolute_difference||0)).slice(0,10);
    Plotly.react($('vcBreakPlot'),[{type:'bar',orientation:'h',x:sorted.map(x=>x.absolute_difference||0),y:sorted.map(x=>x.trade_id),marker:{color:'#ffbd6d'}}],{...riskPlotLayout(),yaxis:{automargin:true}},riskPlotOptions());
  }
  if($('vcScatterPlot')){
    const clean=rows.filter(x=>x.independent_unit_price!=null);
    Plotly.react($('vcScatterPlot'),[{mode:'markers',type:'scatter',x:clean.map(x=>x.desk_unit_price),y:clean.map(x=>x.independent_unit_price),
      text:clean.map(x=>x.trade_id),marker:{size:12,color:clean.map(x=>x.status==='FAIL'?'#c85b69':x.status==='REVIEW'?'#ffbd6d':'#56e6c4')}}],
      {...riskPlotLayout(),xaxis:{title:'Desk price'},yaxis:{title:'Independent price'}},riskPlotOptions());
  }
  if($('vcWaterfallPlot')){
    Plotly.react($('vcWaterfallPlot'),[{type:'waterfall',x:['Desk',...rows.map(x=>x.trade_id),'Independent'],y:[r.desk_value,...rows.map(x=>x.signed_difference||0),-(r.desk_value+rows.reduce((a,x)=>a+(+x.signed_difference||0),0))],
      measure:['absolute',...rows.map(()=> 'relative'),'total']}],riskPlotLayout(),riskPlotOptions());
  }
  if($('vcAdjustmentPlot')){
    Plotly.react($('vcAdjustmentPlot'),[{type:'bar',x:(r.adjustments||[]).map(x=>x.category),y:(r.adjustments||[]).map(x=>x.monetary_amount||0),
      marker:{color:'#a98be8'}}],riskPlotLayout(),riskPlotOptions());
  }
  if($('vcHierarchyPlot')){
    const levels={};(r.hierarchy||[]).forEach(x=>levels[x.suggested_classification]=(levels[x.suggested_classification]||0)+1);
    Plotly.react($('vcHierarchyPlot'),[{type:'pie',labels:Object.keys(levels),values:Object.values(levels),hole:.45}],riskPlotLayout(),riskPlotOptions());
  }
}
