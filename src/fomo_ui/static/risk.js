const riskTabs=[
  'Overview','Greeks','Scenario heatmap','Volatility risk','Dynamic hedging',
  'Concentration','VaR & ES','Historical stress','Hedge optimizer','Backtesting'
];
const riskLab={
  tab:0,portfolios:[],portfolioId:null,cache:{},loading:false,error:'',
  requestId:0
};

function showRiskAnalytics(){
  $('main').hidden=true;
  $('volatilityLab').hidden=true;
  $('riskAnalytics').hidden=false;
  if(!riskLab.portfolios.length&&!riskLab.loading)loadRiskPortfolios();
  else renderRiskAnalytics();
}

async function loadRiskPortfolios(refresh=false){
  riskLab.loading=true;riskLab.error='';
  renderRiskAnalytics();
  try{
    const response=await fetch('/api/risk/portfolios');
    const data=await riskJson(response);
    riskLab.portfolios=data;
    if(!riskLab.portfolios.some(x=>x.portfolio_id===riskLab.portfolioId)){
      riskLab.portfolioId=riskLab.portfolios[0]?.portfolio_id||null;
    }
    if(refresh)riskLab.cache={};
    riskLab.loading=false;
    renderRiskAnalytics();
    if(riskLab.portfolioId&&!refresh)loadRiskTab();
    else if(riskLab.portfolioId)loadRiskTab();
  }catch(error){
    riskLab.loading=false;riskLab.error=error.message;renderRiskAnalytics();
  }
}

function renderRiskAnalytics(){
  const root=$('riskAnalytics');if(!root)return;
  const selected=riskLab.portfolios.find(x=>x.portfolio_id===riskLab.portfolioId);
  root.innerHTML='<div class="row title"><div><small>Portfolio intelligence &nbsp; / &nbsp; '+
    '<span class="green">Risk analytics</span></small><h1>Risk Analytics</h1></div>'+
    '<div class="toolbar"><button onclick="refreshRisk()">Refresh analytics</button>'+
    '<button class="primary" onclick="exportRiskData()">↓ Export data</button></div></div>'+
    '<section class="risk-toolbar"><div class="toolbar">'+
    '<label>Portfolio<select id="riskPortfolio"><option value="">Loading portfolios…</option></select></label>'+
    '<div class="risk-context"><small>Currency</small><b>'+escapeHtml(selected?.currency||'USD')+'</b></div>'+
    '<div class="risk-context"><small>Open trades</small><b>'+fmt(selected?.open_trade_count||0,0)+'</b></div>'+
    '<div class="risk-context"><small>Positions</small><b>'+fmt(selected?.position_count||0,0)+'</b></div>'+
    '<button onclick="createRiskPortfolio()">New portfolio</button>'+
    '<button onclick="duplicateRiskPortfolio()" '+(!riskLab.portfolioId?'disabled':'')+'>Duplicate</button>'+
    '<button onclick="deleteRiskPortfolio()" '+(!riskLab.portfolioId?'disabled':'')+'>Delete</button>'+
    '<button onclick="importRiskPortfolio()">Import CSV/JSON</button>'+
    '<span class="warn-small">Full-revaluation source APIs · no commodity or strategy factors</span>'+
    '</div></section><nav id="riskSubtabs"></nav><div id="riskContent" aria-live="polite"></div>';
  $('riskPortfolio').innerHTML=riskLab.portfolios.length?
    riskLab.portfolios.map(item=>
      '<option value="'+escapeHtml(item.portfolio_id)+'" '+(item.portfolio_id===riskLab.portfolioId?'selected':'')+'>'+
      escapeHtml(item.name)+'</option>').join(''):
    '<option value="">No saved portfolios</option>';
  $('riskPortfolio').disabled=!riskLab.portfolios.length;
  $('riskPortfolio').onchange=()=>{
    riskLab.portfolioId=$('riskPortfolio').value;riskLab.cache={};riskLab.error='';
    renderRiskAnalytics();loadRiskTab();
  };
  $('riskSubtabs').innerHTML=riskTabs.map((name,index)=>
    '<button class="'+(riskLab.tab===index?'on':'')+'" onclick="selectRiskTab('+index+')">'+
    name+'</button>').join('');
  renderRiskContent();
}

async function createRiskPortfolio(){
  const name=prompt('Portfolio name','New Portfolio');
  if(!name)return;
  const portfolio=await riskJson(await fetch('/api/portfolios',{
    method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({name,currency:'USD'})
  }));
  riskLab.portfolioId=portfolio.portfolio_id;
  await loadRiskPortfolios(true);
}
async function duplicateRiskPortfolio(){
  if(!riskLab.portfolioId)return;
  const duplicate=await riskJson(await fetch('/api/portfolios/'+riskLab.portfolioId+'/duplicate',{
    method:'POST',headers:{'Content-Type':'application/json'},body:'{}'
  }));
  riskLab.portfolioId=duplicate.portfolio_id;await loadRiskPortfolios(true);
}
async function deleteRiskPortfolio(){
  if(!riskLab.portfolioId||!confirm('Delete the selected portfolio?'))return;
  const response=await fetch('/api/portfolios/'+riskLab.portfolioId,{method:'DELETE'});
  if(!response.ok)throw Error('Portfolio deletion failed.');
  riskLab.portfolioId=null;await loadRiskPortfolios(true);
}
async function importRiskPortfolio(){
  const input=document.createElement('input');input.type='file';input.accept='.csv,.json';
  input.onchange=async()=>{
    const file=input.files[0];if(!file)return;
    const format=file.name.toLowerCase().endsWith('.csv')?'csv':'json';
    const response=await fetch('/api/portfolios/import?format='+format,{
      method:'POST',headers:{'Content-Type':format==='csv'?'text/csv':'application/json'},
      body:await file.text()
    });
    const imported=await riskJson(response);
    riskLab.portfolioId=imported[0]?.portfolio_id||null;
    await loadRiskPortfolios(true);
  };
  input.click();
}

function selectRiskTab(index){
  riskLab.tab=index;riskLab.error='';
  renderRiskAnalytics();loadRiskTab();
}

function riskPath(){
  if(!riskLab.portfolioId)return null;
  return '/api/risk/'+encodeURIComponent(riskLab.portfolioId);
}

function riskRequest(tab){
  const base=riskPath();
  const endpoints=['/overview','/greeks','/scenarios','/volatility','/hedging',
    '/concentration','/var','/historical-stress','/optimizer','/backtest'];
  const method=['GET','GET','POST','GET','POST','GET','POST','POST','POST','POST'][tab];
  const body=[
    null,null,
    {spot_shocks:[-.1,-.05,0,.05,.1],vol_shocks:[-.05,-.02,0,.02,.05]},
    null,{horizon_days:5,paths:100,steps:10,seed:7,transaction_cost_bps:5},
    null,{confidence:.99,horizon_days:1,samples:1000,seed:7},
    {},{},{}
  ][tab];
  return {url:base+endpoints[tab],options:method==='GET'?{}:{
    method,headers:{'Content-Type':'application/json'},body:JSON.stringify(body)
  }};
}

async function loadRiskTab(){
  if(!riskLab.portfolioId)return;
  if(riskLab.cache[riskLab.tab]){renderRiskContent();return}
  const id=++riskLab.requestId;
  riskLab.loading=true;riskLab.error='';renderRiskContent();
  try{
    const request=riskRequest(riskLab.tab),response=await fetch(request.url,request.options);
    const data=await riskJson(response);
    if(id!==riskLab.requestId)return;
    riskLab.cache[riskLab.tab]=data;
  }catch(error){
    if(id!==riskLab.requestId)return;
    riskLab.error=error.message;
  }finally{
    if(id===riskLab.requestId){riskLab.loading=false;renderRiskAnalytics()}
  }
}

async function riskJson(response){
  let data={};
  try{data=await response.json()}catch(_){throw Error('Risk API returned an invalid response.')}
  if(!response.ok){
    const detail=Array.isArray(data.detail)?data.detail.map(x=>x.msg).join(' · '):data.detail;
    throw Error(detail||'Risk analytics request failed.');
  }
  return data;
}

async function refreshRisk(){
  riskLab.cache={};
  riskLab.requestId++;
  await loadRiskPortfolios(true);
}

function renderRiskContent(){
  const target=$('riskContent');if(!target)return;
  if(riskLab.loading){target.innerHTML='<section><span class="warn-small loading">Loading '+escapeHtml(riskTabs[riskLab.tab])+'…</span></section>';return}
  if(riskLab.error){target.innerHTML='<div class="error">'+escapeHtml(riskLab.error)+'</div>';return}
  if(!riskLab.portfolioId){
    target.innerHTML='<section class="risk-empty"><h2>No portfolio selected</h2>'+
      '<p class="muted">Create or import a portfolio through the portfolio API, then refresh Risk Analytics.</p></section>';
    return;
  }
  const data=riskLab.cache[riskLab.tab];
  if(!data){target.innerHTML='<section>Request pending…</section>';return}
  const renderers=[
    renderRiskOverview,renderRiskGreeks,renderRiskScenarios,renderRiskVolatility,
    renderRiskHedging,renderRiskConcentration,renderRiskVar,renderRiskHistorical,
    renderRiskOptimizer,renderRiskBacktest
  ];
  renderers[riskLab.tab](data);
}

function riskUnavailable(data){
  if(data?.available!==false)return '';
  return '<section class="risk-unavailable"><h2>Calculation unavailable</h2><p>'+
    escapeHtml(data.reason||'The required source factors are not available.')+'</p></section>';
}

function riskFactors(data){
  const items=Object.entries(data?.availability||{}).filter(([,value])=>value?.available===false);
  if(!items.length)return '';
  return '<details class="risk-factors"><summary>Unavailable / externally supplied risk factors ('+items.length+')</summary>'+
    '<table><tr><th>Factor</th><th>Status</th><th>Reason</th></tr>'+
    items.map(([name,value])=>'<tr><td>'+escapeHtml(name.replaceAll('_',' '))+'</td><td><span class="badge risk-badge">Unavailable</span></td><td>'+
      escapeHtml(value.reason||'Not supplied')+'</td></tr>').join('')+'</table></details>';
}

function renderRiskOverview(data){
  const value=data.valuation||{},positions=data.positions||[];
  $('riskContent').innerHTML=riskMetrics([
    ['Portfolio value',riskMoney(value.total),'Signed market value'],
    ['Open positions',fmt(positions.length,0),'Net positions'],
    ['Gross exposure',riskMoney(data.concentration?.gross_exposure),'Market value'],
    ['HHI concentration',fmt(data.concentration?.herfindahl,4),'0 diversified · 1 concentrated']
  ])+('<div class="risk-chart-grid"><section class="night"><div class="row"><h2>Position value</h2><small>Signed market value</small></div>'+
    '<div class="plot risk-plot" id="riskPositionPlot"></div></section><section><h2>Exposure mix</h2><small>Absolute position contribution</small>'+
    '<div class="risk-plot" id="riskExposurePlot"></div></section></div>')+
    riskTable('Position inventory',['Instrument','Underlying','Quantity','Multiplier','Unit value','Market value'],positions.map(row=>[
      escapeHtml(row.instrument),escapeHtml((row.tickers||[]).join(', ')||'Cash'),numeric(row.quantity),
      numeric(row.multiplier),riskMoney(row.unit_value),riskMoney(row.market_value)
    ]),'Values use the portfolio engine’s existing product adapters.')+riskFactors(data);
  riskBar('riskPositionPlot',positions.map(x=>x.label),positions.map(x=>x.market_value),'#56e6c4','Market value');
  riskPie('riskExposurePlot',positions.map(x=>x.label),positions.map(x=>Math.abs(Number(x.market_value)||0)));
}

function renderRiskGreeks(data){
  const greeks=data.greeks||{},tickers=data.tickers||[];
  const rows=[];
  tickers.forEach(ticker=>{
    Object.entries(greeks).forEach(([name,values])=>{
      rows.push([ticker,name.toUpperCase(),numeric(values[ticker])]);
    });
  });
  $('riskContent').innerHTML=riskMetrics([
    ['Method','Finite difference',data.method||'Full revaluation'],
    ['Underlyings',fmt(tickers.length,0),'Independent risk factors'],
    ['First-order Greeks',fmt(5,0),'Delta, gamma, vega, rho, dividend delta'],
    ['Higher-order Greeks',Object.hasOwn(greeks,'speed')?'Available':'Unavailable','Speed, vomma, vanna']
  ])+riskTable('Portfolio sensitivities',['Underlying','Greek','Value'],rows,
    'Greeks are produced by full portfolio repricing around the frozen market context.')+riskFactors(data);
}

function renderRiskScenarios(data){
  const rows=data.rows||[];
  $('riskContent').innerHTML=riskMetrics([
    ['Scenario count',fmt(rows.length,0),'Spot × volatility grid'],
    ['Method','Full revaluation',data.method||'Portfolio risk API'],
    ['Base value',riskMoney(rows[0]?.base_value),'Frozen portfolio'],
    ['Worst loss',riskMoney(Math.max(...(rows.map(x=>-x.pnl||0)),0)),'Scenario maximum']
  ])+'<section class="night"><div class="row"><h2>Spot / volatility P&L heatmap</h2><small>Green = gain · red = loss</small></div>'+
    '<div id="riskScenarioPlot" class="risk-plot"></div></section>'+
    riskTable('Scenario detail',['Scenario','Base value','Shocked value','P&L','Market loads'],
      rows.map(row=>[escapeHtml(row.scenario),riskMoney(row.base_value),riskMoney(row.shocked_value),
        riskMoney(row.pnl),escapeHtml(JSON.stringify(row.market_loads||{}))]))+riskFactors(data);
  if(data.pnl_matrix?.length)riskHeatmap(
    'riskScenarioPlot',data.spot_shocks,data.vol_shocks,data.pnl_matrix,'P&L'
  );
}

function renderRiskVolatility(data){
  const tickers=data.tickers||[],buckets=data.vega_buckets||{};
  const rows=tickers.map(ticker=>[
    escapeHtml(ticker),riskPercent(data.current_volatility?.[ticker]?.volatility,2),
    numeric(buckets[ticker]),escapeHtml(data.current_volatility?.[ticker]?.source||'Unavailable')
  ]);
  $('riskContent').innerHTML=riskMetrics([
    ['Vega horizon',fmt(data.days,0)+' days','Market volatility lookup'],
    ['Vega buckets',fmt(tickers.length,0),'By underlying'],
    ['Correlation sensitivity',data.correlation_sensitivity?'Available':'Unavailable','Matrix input required'],
    ['Method','Finite difference','Portfolio full revaluation']
  ])+'<section class="night"><div class="row"><h2>Vega by underlying</h2><small>Portfolio value / +1.0 volatility</small></div>'+
    '<div id="riskVegaPlot" class="risk-plot"></div></section>'+
    riskTable('Volatility factors',['Underlying','Current volatility','Vega','Source'],rows,
      'A caller-supplied correlation matrix is required before correlation sensitivities can be shown.')+
    riskCorrelation(data.correlation_sensitivity,tickers)+riskFactors(data);
  riskBar('riskVegaPlot',tickers,tickers.map(x=>buckets[x]),'#a98be8','Vega');
  if(data.correlation_sensitivity){
    riskMatrix('riskCorrelationPlot',tickers,tickers,data.correlation_sensitivity);
  }
}

function riskCorrelation(matrix,tickers){
  if(!matrix)return '<section><h2>Correlation sensitivity</h2><p class="muted">Unavailable: no correlation matrix was supplied.</p></section>';
  return '<section><h2>Correlation sensitivity</h2><div id="riskCorrelationPlot" class="risk-plot"></div></section>';
}

function renderRiskHedging(data){
  $('riskContent').innerHTML=riskUnavailable(data);
  if(data.available===false){$('riskContent').insertAdjacentHTML('beforeend',riskFactors(data));return}
  $('riskContent').innerHTML=riskMetrics([
    ['Mean hedge P&L',riskMoney(data.mean_pnl),'Terminal'],
    ['P&L volatility',riskMoney(data.pnl_std),'Cross-path'],
    ['Mean transaction cost',riskMoney(data.mean_cost),'Ledger fees'],
    ['Underlying',escapeHtml(data.ticker||'—'),fmt(data.horizon_days,0)+' days']
  ])+'<section class="night"><div class="row"><h2>Terminal hedge P&L distribution</h2><small>GBM paths · full-revaluation delta targets</small></div>'+
    '<div id="riskHedgePlot" class="risk-plot"></div></section>'+
    riskTable('Hedge market inputs',['Factor','Value','Source'],[
      ['Rate',percent(data.rate,4),escapeHtml(data.sources?.rate||'—')],
      ['Dividend yield',percent(data.dividend_yield,4),escapeHtml(data.sources?.dividend_yield||'—')],
      ['Volatility',percent(data.volatility,2),escapeHtml(data.sources?.volatility||'—')]
    ],'The simulator uses a transaction ledger and rebalances from source portfolio delta callbacks.')+riskFactors(data);
  riskHistogram('riskHedgePlot',data.terminal_pnl||[],'Terminal P&L');
}

function renderRiskConcentration(data){
  const metrics=data.metrics||{},weights=metrics.weights||{};
  $('riskContent').innerHTML=riskMetrics([
    ['Gross exposure',riskMoney(metrics.gross_exposure),'Absolute market value'],
    ['Net exposure',riskMoney(metrics.net_exposure),'Signed market value'],
    ['HHI',fmt(metrics.herfindahl,4),'Concentration index'],
    ['Effective names',fmt(metrics.effective_names,2),'1 / HHI']
  ])+'<section><div class="row"><h2>Concentration by net position</h2><small>Largest: '+escapeHtml(metrics.largest_exposure||'None')+'</small></div>'+
    '<div id="riskConcentrationPlot" class="risk-plot"></div></section>'+
    riskTable('Exposure weights',['Exposure','Weight'],Object.entries(weights).map(([name,value])=>[
      escapeHtml(name),percent(value,2)
    ]),'Weights are based on absolute net market value, not liquidity or capital allocation.')+riskFactors(data);
  riskPie('riskConcentrationPlot',Object.keys(weights),Object.values(weights));
}

function renderRiskVar(data){
  $('riskContent').innerHTML=riskUnavailable(data);
  if(data.available===false){$('riskContent').insertAdjacentHTML('beforeend',riskFactors(data));return}
  $('riskContent').innerHTML=riskMetrics([
    ['VaR',riskMoney(data.metrics?.var),percent(data.metrics?.confidence,1)+' confidence'],
    ['Expected Shortfall',riskMoney(data.metrics?.expected_shortfall),'Average beyond VaR'],
    ['Sample mean',riskMoney(data.sample_mean),'MC loss distribution'],
    ['Sample volatility',riskMoney(data.sample_std),data.method]
  ])+'<section class="night"><div class="row"><h2>Monte Carlo loss distribution</h2><small>Positive values are losses</small></div>'+
    '<div id="riskVarPlot" class="risk-plot"></div></section>'+
    riskTable('Volatility observations',['Underlying','Source'],Object.entries(data.sources||{}).map(([name,source])=>[
      escapeHtml(name),escapeHtml(source)
    ]),'VaR and ES are computed in Python from the source loss samples.')+riskFactors(data);
  riskHistogram('riskVarPlot',data.losses||[],'Loss');
}

function renderRiskHistorical(data){
  const controls='<section><div class="row"><div><h2>Historical factor observations</h2>'+
    '<small>Not invented or downloaded by Risk Analytics. Paste caller-owned return observations.</small></div>'+
    '<button class="primary" onclick="runHistoricalRisk()">Run stress</button></div>'+
    '<label>Returns JSON<input id="riskReturns" value="[-0.02,-0.05,0.03,-0.01]" aria-label="Historical returns JSON"></label>'+
    '<small class="note">For one underlying, provide a numeric array. For multiple underlyings, provide rows or a ticker-keyed object.</small></section>';
  let result=riskUnavailable(data);
  if(data.available!==false){
    result+=riskMetrics([
      ['Historical VaR',riskMoney(data.metrics?.var),'Empirical quantile'],
      ['Historical ES',riskMoney(data.metrics?.expected_shortfall),'Tail average'],
      ['Stress count',fmt(data.rows?.length,0),'Observed factor vectors'],
      ['Method','Full revaluation',data.method]
    ])+riskTable('Historical losses',['Date','Factor','Shocks','Loss'],(data.rows||[]).map(row=>[
      escapeHtml(row.date),escapeHtml(row.factor),escapeHtml(JSON.stringify(row.shocks)),riskMoney(row.loss)
    ]));
  }
  $('riskContent').innerHTML=controls+result+riskFactors(data);
}

async function runHistoricalRisk(){
  try{
    const returns=JSON.parse($('riskReturns').value);
    await runRiskAction('historical-stress',{returns});
  }catch(error){riskActionError(error)}
}

function renderRiskOptimizer(data){
  $('riskContent').innerHTML=riskUnavailable(data);
  if(data.available===false){$('riskContent').insertAdjacentHTML('beforeend',riskFactors(data));return}
  $('riskContent').innerHTML=riskMetrics([
    ['Status',data.success?'Feasible':'Review',data.message],
    ['Objective',numeric(data.objective),'Residual variance + costs'],
    ['Maximum residual',numeric(Math.max(...(data.residual||[]).map(x=>Math.abs(x)),0)),'Target exposure'],
    ['Source',data.sources,'Portfolio Greeks by default']
  ])+riskTable('Optimized hedge',['Instrument','Quantity','Direction'],(data.instruments||[]).map((name,index)=>[
    escapeHtml(name),numeric(data.quantities?.[index]),Number(data.quantities?.[index])<0?'Sell hedge':'Buy hedge'
  ]))+riskTable('Residual factor exposure',['Factor','Residual'],(data.factors||[]).map((name,index)=>[
    escapeHtml(name),numeric(data.residual?.[index])
  ]),'The default optimizer pairs full-revaluation portfolio delta with unit-stock hedges. Additional hedge instruments require caller-supplied sensitivities.')+
    riskFactors(data);
}

function renderRiskBacktest(data){
  const controls='<section><div class="row"><div><h2>VaR exception backtest</h2>'+
    '<small>Uses caller-supplied realized P&L and VaR history.</small></div><button class="primary" onclick="runRiskBacktest()">Run backtest</button></div>'+
    '<div class="two"><label>Realized P&L JSON<input id="riskPnl" value="[-1,-2,3,-8,1,-1,4]"></label>'+
    '<label>VaR limit (scalar or JSON array)<input id="riskLimits" value="5"></label></div></section>';
  let result=riskUnavailable(data);
  if(data.available!==false&&data.result){
    const row=data.result;
    result+=riskMetrics([
      ['Coverage test',row.passed?'Pass':'Review',percent(row.confidence,1)+' VaR'],
      ['Exceptions',fmt(row.exceptions,0)+' / '+fmt(row.observations,0),'Observed / observations'],
      ['Exception rate',percent(row.exception_rate,2),'Expected '+percent(row.expected_rate,2)],
      ['Kupiec p-value',numeric(row.p_value),numeric(row.kupiec_lr)+' likelihood ratio']
    ])+riskTable('Exception sequence',['Observation','Exception'],(data.exceptions||[]).map((flag,index)=>[
      index+1,flag?'Breach':'Within limit'
    ]));
  }
  $('riskContent').innerHTML=controls+result+riskFactors(data);
}

async function runRiskBacktest(){
  try{
    const realized_pnl=JSON.parse($('riskPnl').value),raw=$('riskLimits').value.trim();
    const varLimit=raw.startsWith('[')?JSON.parse(raw):Number(raw);
    await runRiskAction('backtest',{realized_pnl,var:varLimit,confidence:.99,significance:.05});
  }catch(error){riskActionError(error)}
}

async function runRiskAction(endpoint,payload){
  riskLab.loading=true;riskLab.error='';renderRiskContent();
  const response=await fetch(riskPath()+'/'+endpoint,{
    method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(payload)
  });
  const data=await riskJson(response);
  riskLab.cache[riskLab.tab]=data;riskLab.loading=false;renderRiskAnalytics();
}

function riskActionError(error){
  riskLab.loading=false;riskLab.error=error.message;renderRiskAnalytics();
}

function riskMetrics(items){
  return metrics(items,'risk-metrics');
}

function riskTable(title,heads,rows,note=''){
  return table(title,heads,rows,note,'risk-table');
}

function riskMoney(value){
  return value===null||value===undefined||!Number.isFinite(+value)?'—':position(Math.abs(+value)<.005?0:value);
}

function riskPercent(value,digits=2){
  return value===null||value===undefined||!Number.isFinite(+value)?'—':percent(value,digits);
}

function riskBar(id,labels,values,color,name){
  const target=$(id);if(!target)return;
  const valid=(labels||[]).map((label,index)=>({label,value:Number(values?.[index])}))
    .filter(x=>Number.isFinite(x.value));
  if(!valid.length){target.innerHTML='<span class="muted">No values available</span>';return}
  Plotly.react(target,[{
    type:'bar',name,x:valid.map(x=>x.label),y:valid.map(x=>x.value),
    marker:{color},hovertemplate:'%{x}<br>%{y:,.2f}<extra></extra>'
  }],riskPlotLayout(),riskPlotOptions());
}

function riskPie(id,labels,values){
  const target=$(id);if(!target)return;
  Plotly.react(target,[{
    type:'pie',labels:labels||[],values:values||[],hole:.46,
    marker:{colors:['#56e6c4','#a98be8','#ffbd6d','#76b7e8','#e27d91','#8ed1a7']},
    textinfo:'label+percent',hovertemplate:'%{label}<br>%{value:,.2f}<extra></extra>'
  }],{...riskPlotLayout(false),showlegend:true,margin:{l:20,r:20,t:15,b:20}},riskPlotOptions());
}

function riskHeatmap(id,x,y,z,title){
  const target=$(id);if(!target)return;
  Plotly.react(target,[{
    type:'heatmap',texttemplate:'%{z:,.2f}',textfont:{size:12},z:z||[],x:x||[],y:y||[],colorscale:[
      [0,'#b64b5c'],[.5,'#f1f4f6'],[1,'#20a98b']
    ],zmid:0,colorbar:{title},hovertemplate:
      'Spot %{x:.1%}<br>Volatility %{y:.1%}<br>'+title+' %{z:,.2f}<extra></extra>'
  }],{
    ...riskPlotLayout(),
    xaxis:{title:'Spot shock',tickformat:'.0%',gridcolor:'#294258'},
    yaxis:{title:'Volatility shock',tickformat:'.0%',gridcolor:'#294258'}
  },riskPlotOptions());
}

function riskMatrix(id,x,y,z){
  const target=$(id);if(!target)return;
  Plotly.react(target,[{
    type:'heatmap',x,y,z,colorscale:'RdBu',zmid:0,
    colorbar:{title:'Sensitivity'},hovertemplate:'%{x} / %{y}<br>%{z:,.5f}<extra></extra>'
  }],riskPlotLayout(),riskPlotOptions());
}

function riskHistogram(id,values,name){
  const target=$(id);if(!target)return;
  Plotly.react(target,[{
    type:'histogram',x:values||[],name,marker:{color:'#56e6c4',line:{color:'#102339',width:1}},
    nbinsx:30
  }],{...riskPlotLayout(),xaxis:{title:name,gridcolor:'#294258'},yaxis:{title:'Paths',gridcolor:'#294258'}},riskPlotOptions());
}

function riskPlotLayout(dark=true){
  return {
    paper_bgcolor:dark?'#102339':'#fff',plot_bgcolor:dark?'#102339':'#fff',
    font:{family:'Inter, Segoe UI, sans-serif',size:13,color:dark?'#dbe8f3':'#18354c'},margin:{l:65,r:25,t:28,b:52},
    xaxis:{gridcolor:dark?'#294258':'#e2e9ee'},yaxis:{gridcolor:dark?'#294258':'#e2e9ee'},
    bargap:.25
  };
}

function riskPlotOptions(){
  return {responsive:true,displaylogo:false,displayModeBar:false};
}

function exportRiskData(){
  if(!riskLab.portfolioId)return;
  const data={portfolio_id:riskLab.portfolioId,tab:riskTabs[riskLab.tab],
    data:riskLab.cache[riskLab.tab]||{}};
  const blob=new Blob([JSON.stringify(data,null,2)],{type:'application/json'});
  const anchor=document.createElement('a');
  anchor.download='risk-analytics-'+riskLab.portfolioId+'.json';
  anchor.href=URL.createObjectURL(blob);anchor.click();
  setTimeout(()=>URL.revokeObjectURL(anchor.href),500);
}
