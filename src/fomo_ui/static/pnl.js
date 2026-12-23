const dayCases=[1,2,3,4,5,6,11,12,13,18];
const explainNames={greek:'Opening Greeks',sequential:'Full revaluation',shapley:'Shapley'};
const tradeSample='trade_id,instrument,ticker,side,quantity,multiplier,option_type,strike,days,engine,vol_model\nNVDA-C1,european,NVDA,long,2,100,call,265,30,bsm,svi\nNVDA-P1,european,NVDA,short,1,100,put,265,30,bsm,svi\n';
async function importTrades(file){
  if(!file)return;
  const p=pnlLab;
  closeReset();const id=p.requestId;p.loading=true;renderPnlWorkspace();
  try{
    if(file.size>4000000)throw Error('Choose a CSV smaller than 4 MB.');
    const data=await pnlJson(await fetch('/api/pnl/trades',{method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({name:file.name.replace(/\.csv$/i,''),csv:await file.text()})}));
    if(id!==p.requestId)return;
    p.portfolios.unshift(data);p.portfolioId=data.portfolio_id;
  }catch(e){if(id===p.requestId)p.error=e.message}
  if(id===p.requestId){p.loading=false;renderPnlWorkspace()}
}
function attributionTabs(r){
  if(r.rows)return '';
  return '<nav class="methodTabs">'+['Overview',...Object.values(explainNames)].map((name,i)=>
    '<button aria-pressed="'+(i===pnlLab.tab)+'" class="'+(i===pnlLab.tab?'on':'')+'" onclick="pnlLab.tab='+i+';renderPnlWorkspace()">'+name+'</button>').join('')+'</nav>';
}
function explanationTotals(r,method){
  const change=method==='sequential'?r.sequential?.change:r[method]?.estimate;
  if(![change,r.lifecycle_pnl,r.cash_flows,r.economic_pnl].every(Number.isFinite))return null;
  const total=change+r.lifecycle_pnl+r.cash_flows;
  return {change,total,gap:r.economic_pnl-total};
}
function explanationComparison(r){
  const rows=Object.entries(explainNames).map(([key,name])=>{
    const result=explanationTotals(r,key);
    return [name,riskMoney(result?.total),riskMoney(result?.gap)];
  });
  return riskTable('Same portfolio, different methods',['Method','Explained','Unexplained'],rows,
    'Each row includes lifecycle and cash once. A zero residual shows reconciliation only. A dash means the method is unavailable.');
}
function methodSummary(r){
  const method=Object.keys(explainNames)[pnlLab.tab-1],data=r[method];
  const totals=explanationTotals(r,method),value=totals?.change;
  if(!Number.isFinite(value))return '<section>This method is unavailable for this run.</section>';
  const rows=pnlBridge({...r,methodology:method}),total=totals.total;
  const detail={
    greek:'Opening sensitivities approximate the market move. Time roll and contract events can appear in lifecycle. Missing sensitivities stay in the residual.',
    sequential:'Each factor reprices the previous step. The chosen order affects the allocation of interactions.',
    shapley:'The average incremental P&L across '+fmt(data.permutations,0)+' factor orders shares interactions across drivers.'
  };
  let html='<section><h2>'+explainNames[method]+'</h2><small class="note">'+detail[method]+' The saved run retains its original method.</small></section>'+
    metrics([['Economic P&L',moneyColor(r.economic_pnl),'Same portfolio'],['Market contribution',moneyColor(value),'Before lifecycle and cash'],['Explained',moneyColor(total),'Including lifecycle and cash'],['Unexplained',moneyColor(r.economic_pnl-total),'Economic − explained']])+
    '<div class="pnl-grid"><section class="night"><h2>Contribution by driver</h2><div id="pnlPlot" class="pnl-plot"></div></section>'+
    riskTable('Attribution',['Driver','P&L'],rows.map(([k,v])=>[escapeHtml(k.replaceAll('_',' ')),moneyColor(v)]).concat([['Total',moneyColor(total)]]))+'</div>';
  if(method==='sequential')html+=riskTable('Repricing steps',['Factor','Change','Portfolio value'],data.rows.map(x=>[escapeHtml(x.factor),moneyColor(x.pnl),riskMoney(x.pv)]));
  if(method==='greek'&&data.unavailable_terms?.length)html+='<small>Unavailable terms · '+escapeHtml(data.unavailable_terms.join(', '))+'</small>';
  return html;
}
const pnlLab={portfolioId:'demo',caseId:3,method:'sequential',mode:'scenario',surface:'sticky_strike',
  drafts:Object.create(null),requestId:0,cases:[],portfolios:[],tab:0};
const pnlFields=['pnlOpen','pnlClose','pnlSpotMove','pnlVolMove','pnlRateMove','pnlDividendMove','pnlTimeMove'];
const closeTemplate='date,trade_id,ticker,opening,closing,cash,spot,vol,time,rates,dividends,other';
function downloadText(name,text,type='text/csv'){
  const a=document.createElement('a');a.href=URL.createObjectURL(new Blob([text],{type}));a.download=name;a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),1000);
}
function closeReset(){
  pnlLab.tab=0;++pnlLab.requestId;
  Object.assign(pnlLab,{error:'',loading:false,result:null,persistedRunId:null});
}
async function showPnlAttribution(){
  const p=pnlLab;
  try{
    const [list,cases]=await Promise.all(['/api/portfolios','/api/pnl/demo/cases'].map(async url=>pnlJson(await fetch(url))));
    p.portfolios=list;p.cases=cases.cases.filter(c=>dayCases.includes(c.id)).map((c,i)=>({...c,number:i+1}));
    if(!['demo','file','upload'].includes(p.portfolioId)&&!list.some(x=>x.portfolio_id===p.portfolioId)){
      closeReset();p.portfolioId='demo';
    }
    if(!p.started){p.started=true;return runPnl()}
    renderPnlWorkspace();
  }catch(e){$('pnlAttribution').innerHTML='<section class="error">'+escapeHtml(e.message)+'</section>'}
}
function chooseBook(value){
  closeReset();pnlLab.portfolioId=value;
  if(value==='demo')runPnl();else renderPnlWorkspace();
}
async function importClose(file){
  if(!file)return;
  closeReset();const p=pnlLab,id=p.requestId;p.loading=true;renderPnlWorkspace();
  try{
    if(file.size>4000000)throw Error('Choose a CSV smaller than 4 MB.');
    const r=await pnlJson(await fetch('/api/pnl/close',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({csv:await file.text()})}));
    if(id===p.requestId)p.result={...r,methodology:'Imported',fileName:file.name};
  }catch(e){if(id===p.requestId)p.error=e.message}
  if(id===p.requestId){p.loading=false;renderPnlWorkspace()}
}
function renderPnlWorkspace(){
  const p=pnlLab,r=p.result,demo=p.portfolioId==='demo',file=p.portfolioId==='file',upload=p.portfolioId==='upload',scenario=!demo&&!file&&!upload;
  const book=[{value:'demo',label:'Synthetic demo'},{value:'upload',label:'Upload trades · CSV'},{value:'file',label:'Daily close · CSV'},...p.portfolios.map(x=>({value:x.portfolio_id,label:x.name+' · Scenario'}))];
  let form='<label>Portfolio source<select id="pnlPortfolio" onchange="chooseBook(this.value)">'+selectOptions(book,p.portfolioId)+'</select></label>';
  if(demo)form+='<label>Demo case<select id="pnlCase" onchange="pnlLab.caseId=+this.value;runPnl()">'+selectOptions(p.cases,p.caseId,x=>x.id,x=>x.number+'. '+x.name)+'</select></label>';
  if(upload)form+='<label>Trade book<input type="file" accept=".csv" onchange="importTrades(this.files[0])"></label><button onclick="downloadText(&quot;trade-book.csv&quot;,tradeSample)">Trade template</button>';
  if(file)form+='<label>Signed USD amounts<input type="file" accept=".csv" onchange="importClose(this.files[0])"></label><button onclick="downloadText(\'close-template.csv\',closeTemplate)">CSV template</button>';
  if(scenario){
    form+='<label>Method<select id="pnlMethod" onchange="pnlLab.method=this.value;closeReset();renderPnlWorkspace()">'+selectOptions([{value:'sequential',label:'Full revaluation'},{value:'shapley',label:'Shapley'},{value:'greek',label:'Opening Greeks'}],p.method)+'</select></label>'+
      '<button class="primary" onclick="runPnl()">Run scenario</button><div class="dailyMoves">'+
      pnlFields.map((id,i)=>'<label>'+['Opening ID','Closing ID','Spot ($)','IV (pts)','Rate (decimal)','Dividend (decimal)','Days'][i]+'<input id="'+id+'" '+(i<2?'':'type="number" step="any"')+' value="'+escapeHtml(p.drafts[p.portfolioId]?.[id]??(['scenario-open','scenario-close'][i]||0))+'"></label>').join('')+'</div>';
  }
  const note=upload?'Import open USD positions to a new local portfolio. Replace the sample terms before use. Choose a pricing method and market moves after import.':file?'One date and one row per trade. Enter signed opening and closing values and net cash received. Optional factor columns contain signed P&L excluding cash. Remove unused columns.':demo?'Synthetic portfolio · '+(r?escapeHtml(r.run.opening_timestamp.slice(0,10))+' → '+escapeHtml(r.run.closing_timestamp.slice(0,10)):'10 cases'):'Hypothetical moves from a frozen portfolio · Sticky strike';
  $('pnlAttribution').innerHTML='<div class="row title"><div><small>Portfolio review / USD</small><h1>P&L Attribution</h1></div><div class="row">'+
    (r&&!file?'<button onclick="savePnlRun()">Save run</button>':'')+(r?'<button class="primary" onclick="exportPnlRun()">Export JSON</button>':'')+'</div></div>'+
    '<section><div class="dailyForm">'+form+'</div><small class="note">'+note+'</small></section>'+
    '<details><summary>How to read P&amp;L</summary><p>Economic P&amp;L = closing value − opening value + signed cash. Unexplained = economic P&amp;L − explained P&amp;L. Check individual trades because opposite differences can cancel.</p>'+
    (file?'<p>Daily close reconciles the supplied USD marks and cash. Add factor columns to explain the move. Gross unexplained sums absolute trade differences.</p>':
      '<p>Overview shows the primary explanation. Opening Greeks estimates the move from initial sensitivities. Full revaluation reprices one factor at a time. Shapley averages the effect of each factor across orderings. Compare these views separately.</p><p>Example from demo 3 — a $200.58 spot loss and a $51.41 volatility gain give a $149.17 net loss.</p>')+
    '</details><div id="dailyResults">'+
    (p.error?'<section class="error">'+escapeHtml(p.error)+'</section>':p.loading?'<section>Calculating P&L…</section>':r?attributionTabs(r)+(p.tab&&!file?methodSummary(r):dailySummary(r)):'')+'</div>';
  if(scenario)for(const id of pnlFields){
    const input=$(id);input.disabled=p.loading;
    input.oninput=()=>{(p.drafts[p.portfolioId]??={})[id]=input.value;closeReset();$('dailyResults').textContent='Inputs changed. Run the scenario to update P&L.';document.querySelectorAll('#pnlAttribution .title button').forEach(b=>b.hidden=true)};
  }
  if(r)drawPnlChart();
}
function moneyColor(v){return '<span class="'+(v<-.005?'red':v>.005?'green':'')+'">'+riskMoney(v)+'</span>'}
function dailySummary(r){
  const file=!!r.rows,has=r.explained_pnl!=null,rows=pnlBridge(r),checks=r.controls?.controls||[];
  let trades=r.rows;
  if(!file){
    const grouped=new Map();
    for(const t of r.trade_rows||[]){
      const item=grouped.get(t.trade_id)||{trade_id:t.trade_id,ticker:t.ticker||t.instrument};
      item[t.snapshot_id===r.run.opening_snapshot_id?'opening':'closing']=t.market_value;grouped.set(t.trade_id,item);
    }
    trades=[...grouped.values()].map(x=>({...x,pnl:x.opening==null||x.closing==null?null:x.closing-x.opening}));
  }
  const gross=file?r.gross:null;
  const title=file?escapeHtml(r.fileName)+' · '+escapeHtml(r.day):escapeHtml(r.case_name||'Portfolio scenario');
  let html='<div class="row dailyLine"><h2>'+title+'</h2><small>'+fmt(trades.length,0)+(trades.length===1?' trade · ':' trades · ')+escapeHtml(explainNames[r.methodology]||r.methodology)+'</small></div>'+
    metrics([['Economic P&L',moneyColor(r.economic_pnl),'Close − open + cash'],['Explained',riskMoney(r.explained_pnl),file?'Supplied factors + cash':'Factors + lifecycle + cash'],['Unexplained',riskMoney(r.economic_residual),'Economic − explained'],file?['Gross unexplained',riskMoney(gross),'Sum of absolute trade gaps']:['Exceptions',String(r.exceptions?.length||0),'Individual breaks']])+
    '<section class="dailyLine row"><span>Opening <b>'+riskMoney(r.opening_value)+'</b></span><span>Closing <b>'+riskMoney(r.closing_value)+'</b></span><span>Net cash <b>'+riskMoney(r.cash_flows)+'</b></span><span>'+ (pnlLab.portfolioId==='demo'?'Synthetic desk P&L':'External desk P&L') +' <b>'+riskMoney(r.desk_pnl)+'</b></span></section>';
  if(!has)html+='<section>Factor attribution unavailable. Supply signed contributions in the optional CSV columns.</section>';
  else html+='<div class="pnl-grid"><section class="night"><h2>Explained P&L waterfall</h2><div id="pnlPlot" class="pnl-plot"></div></section>'+
    riskTable('Factor contributions',['Driver','P&L'],rows.map(([name,v])=>[escapeHtml(name.replaceAll('_',' ')),moneyColor(v)]).concat([['<b>Total explained</b>',moneyColor(r.explained_pnl)]]),file?'Imported contributions. No independent repricing.':'Unexplained P&L is excluded from this total.')+'</div>';
  if(!file)html+=explanationComparison(r);
  if(gross>.005)html+='<section class="warn-small">Review trade-level residuals totaling '+riskMoney(gross)+' in absolute value.</section>';
  if(r.exceptions?.length)html+=riskTable('Exceptions',['Type','Detail'],r.exceptions.map(x=>[escapeHtml(x.category||x.type||x.code||'Review'),escapeHtml(x.message||x.reason||x.description||x.control||(x.impact!=null?'Impact '+riskMoney(x.impact):'Check exported details'))]));
  html+=riskTable('Trade breakdown',['Trade','Ticker','Opening','Closing',...(file?['Cash','P&L','Residual']:['Value change'])],
    trades.slice().sort((a,b)=>Math.abs(b.pnl)-Math.abs(a.pnl)).map(t=>[escapeHtml(t.trade_id),escapeHtml(t.ticker),riskMoney(t.opening),riskMoney(t.closing),...(file?[riskMoney(t.cash),moneyColor(t.pnl),riskMoney(t.residual)]:[moneyColor(t.pnl)])]),
    file?'Sorted by absolute P&L.':'Value changes exclude cash. An absent endpoint is shown as a dash.');
  if(!file)html+='<details><summary>Reconciliation and opening Greeks</summary>'+riskTable('Checks',['Control','Residual','Status'],checks.map(x=>[escapeHtml(x.control),riskMoney(x.residual),escapeHtml(x.status)]))+riskTable('Opening Greek estimates',['Driver','P&L'],Object.entries(r.greek?.factors||{}).map(([k,v])=>[escapeHtml(k),moneyColor(v)]),'Alternative approximation. Do not add to full revaluation.')+'</details>';
  return html;
}
async function runPnl(){
  pnlLab.tab=0;
  if(pnlLab.portfolioId!=='demo'){
    const draft=pnlLab.drafts[pnlLab.portfolioId]??={};
    for(const id of pnlFields){
      const input=$(id);
      if(input.validity.badInput){input.reportValidity();return}
      draft[id]=input.value;
    }
  }
  pnlLab.result=null;pnlLab.persistedRunId=null;pnlLab.allResults=null;
  const requestId=++pnlLab.requestId;
  pnlLab.loading=true;pnlLab.error='';renderPnlWorkspace();
  try{
    if((pnlLab.portfolioId||'demo')==='demo'||!pnlLab.portfolioId){
      const response=await fetch('/api/pnl/demo/'+pnlLab.caseId,{method:'POST'});
      const result=await pnlJson(response);
      if(requestId===pnlLab.requestId){pnlLab.result=result;pnlLab.persistedRunId=null}
    }else{
      const response=await fetch('/api/pnl/portfolios/'+encodeURIComponent(pnlLab.portfolioId)+'/run',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({
          method:pnlLab.method,surface_convention:pnlLab.surface,
          mode:pnlLab.mode,
          opening_snapshot_id:$('pnlOpen').value,closing_snapshot_id:$('pnlClose').value,
          moves:{
            spot:Number($('pnlSpotMove').value)||0,
            vol:(Number($('pnlVolMove').value)||0)/100,
            rate:Number($('pnlRateMove').value)||0,
            dividend_yield:Number($('pnlDividendMove').value)||0,
            time:Number($('pnlTimeMove').value)||0
          }
        })
      });
      const result=await pnlJson(response);
      if(requestId===pnlLab.requestId){pnlLab.result=result;pnlLab.persistedRunId=null}
    }
  }catch(error){if(requestId===pnlLab.requestId)pnlLab.error=error.message}
  if(requestId!==pnlLab.requestId)return;
  pnlLab.loading=false;renderPnlWorkspace();
}
async function pnlJson(response){
  const data=await response.json();
  if(!response.ok)throw Error(data.detail||data.message||'P&L calculation unavailable');
  return data;
}
async function savePnlRun(){
  const current=pnlLab.result;
  if(!pnlLab.result)return;
  const saved=await pnlJson(await fetch('/api/pnl/runs',{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(pnlLab.result)
  }));
  const stored=await fetch('/api/pnl/runs/'+encodeURIComponent(saved.run.run_id)+'/exceptions').then(r=>r.json());
  if(current!==pnlLab.result)return;
  pnlLab.result.exceptions=stored.exceptions||[];
  pnlLab.persistedRunId=saved.run.run_id;
  renderPnlWorkspace();
  alert('Immutable P&L run saved.');
}
async function exportPnlRun(){
  if(!pnlLab.result){alert('Run or load an attribution first.');return}
  const blob=new Blob([JSON.stringify(pnlLab.result,null,2)],{type:'application/json'});
  const link=document.createElement('a');link.href=URL.createObjectURL(blob);
  link.download='pnl-'+(pnlLab.result.run?.run_id||'run')+'.json';link.click();URL.revokeObjectURL(link.href);
}
function pnlBridge(r){
  if(r.rows)return [...Object.entries(r.factors),["Cash flows",r.cash_flows]].filter(([,v])=>v!==0);
  const rows=r.methodology==='sequential'
    ? (r.sequential?.rows||[]).map(row=>[row.factor,row.pnl])
    : Object.entries(r[r.methodology]?.factors||{});
  return [...rows,['Lifecycle',r.lifecycle_pnl],['Cash flows',r.cash_flows]]
    .filter(([,v])=>Number.isFinite(v)&&v!==0);
}
function drawPnlChart(){
  const target=$('pnlPlot'),r=pnlLab.result;if(!target||!r||typeof Plotly==='undefined')return;

  if(pnlLab.tab!==0){
    const method=Object.keys(explainNames)[pnlLab.tab-1];
    const rows=pnlBridge({...r,methodology:method});
    Plotly.react(target,[{type:'bar',x:rows.map(x=>x[0]),y:rows.map(x=>x[1]),
      marker:{color:rows.map(x=>x[1]<0?'#ed6970':'#40cfaf')},hovertemplate:'%{x} · $%{y:.2f}<extra></extra>'}],
      riskPlotLayout(),riskPlotOptions());return;
  }
  if(pnlLab.tab===0){
    const rows=pnlBridge(r);
    Plotly.react(target,[{type:'waterfall',x:[...rows.map(([k])=>k),'Total'],
      y:[...rows.map(([,v])=>v),0],measure:[...rows.map(()=>'relative'),'total'],
      totals:{marker:{color:'#76b7e8'}},increasing:{marker:{color:'#20a98b'}}}],
      riskPlotLayout(),riskPlotOptions());return;
  }
}
