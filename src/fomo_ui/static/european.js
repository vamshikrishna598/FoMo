const state={
  tab:-1,kind:0,position:0,marketMode:0,contractMode:0,
  view:0,horizon:0,range:40,positionView:0,
  result:null,catalog:null,pinned:null,comparison:null,
  requestId:0,catalogId:0,entryLocked:false,overrides:new Set(),
  message:'',loading:false,products:null,exactEntry:null
};
const inputKeys=['spot','vol','rate','dividend_yield'];
const engineLabels={
  bsm:'Black–Scholes–Merton',binomial:'Binomial Tree',mc:'Monte Carlo',
  pde:'Finite Difference PDE',fourier:'Fourier Integration'
};
const modelLabels={
  market_iv:'Market Implied Volatility',linear:'Linear Interpolation',svi:'SVI',
  local_vol:'Dupire Local Volatility',heston:'Heston Stochastic Volatility',
  manual:'Manual Constant Volatility'
};

function setValue(id,value,precision=9){
  if(value===null||value===undefined)return;
  $(id).value=typeof value==='number'?+Number(value).toFixed(precision):value;
}
function read(id){return $(id).value===''?null:+$(id).value}
function ticker(){return $('symbol').value.trim().toUpperCase()}
function selectedSide(){return state.kind?'put':'call'}
function selectedPosition(){return state.position?'short':'long'}
function selectedExpiry(){
  return state.contractMode===0?$('expiry').value:$('customExpiry').value||null;
}
function selectedStrike(){
  if(state.contractMode===0&&$('listedStrike').value){
    const value=Number($('listedStrike').value);
    return Number.isFinite(value)&&value>0?value:null;
  }
  return read('strike');
}
function isManual(){return state.marketMode===1}

function setupButtons(){
  buttons('kind',['Call','Put'],state.kind,i=>{
    if(state.kind!==i){state.kind=i;state.overrides.delete('vol');state.entryLocked=false;setValue('entry',null);scheduleMarket()}
  });
  buttons('side',['Long','Short'],state.position,i=>{state.position=i;schedulePrice()});
  buttons('marketMode',['Snapshot','Manual'],state.marketMode,i=>{
    if(state.marketMode!==i){
      state.marketMode=i;
      state.overrides.clear();
      if(isManual()){
        state.entryLocked=false;
        setValue('entry',null);
      }
      if(i===0)requestMarket(false);else requestPrice();
    }
  });
  buttons('contractMode',['Listed','Custom'],state.contractMode,i=>{
    if(state.contractMode!==i){
      state.contractMode=i;
      state.entryLocked=false;
      setValue('entry',null);
      syncContractMode();
      if(i===0)requestMarket(false);else schedulePrice();
    }
  });
}

async function loadConfiguration(){
  const response=await fetch('/api/products');
  state.products=await response.json();
  configureProducts(state.products);
  $('tickers').innerHTML=state.products.tickers
    .map(symbol=>'<option value="'+symbol+'"></option>').join('');
  $('instrument').innerHTML=state.products.products.filter(p=>['european','american','digital','barrier','basket','variance','autocallable'].includes(p.id)).map(p=>
    '<option value="'+p.id+'" '+(!p.enabled?'disabled':'')+'>'+
    p.label+(p.enabled?'':' · coming soon')+'</option>').join('');
  $('instrument').value='european';
  $('engine').innerHTML=Object.keys(state.products.engine_models)
    .map(x=>'<option value="'+x+'">'+engineLabels[x]+'</option>').join('');
  updateModels();
}

function updateModels(){
  const allowed=state.products?.engine_models[$('engine').value]||['market_iv','linear','svi','manual'];
  const current=$('volModel').value||'svi';
  $('volModel').innerHTML=Object.keys(modelLabels)
    .filter(key=>allowed.includes(key))
    .map(key=>'<option value="'+key+'">'+modelLabels[key]+'</option>').join('');
  $('volModel').value=allowed.includes(current)?current:allowed[0];
  $('compatibility').textContent='Supported: '+allowed.map(x=>modelLabels[x]).join(', ')+'.';
  updateNumericalVisibility();
}
function updateNumericalVisibility(){
  const engine=$('engine').value,model=$('volModel').value;
  $('paths').closest('div')?.parentElement&&(function(){
    $('paths').disabled=engine!=='mc';
    $('seed').disabled=engine!=='mc';
    $('steps').disabled=engine!=='binomial';
    $('timeSteps').disabled=engine!=='pde';
    $('spaceSteps').disabled=engine!=='pde';
    $('stepsPerDay').disabled=!(engine==='mc'&&(model==='local_vol'||model==='heston'));
    $('mcMethod').disabled=!(engine==='mc'&&['market_iv','linear','svi','manual'].includes(model));
  })();
}

function syncContractMode(){
  const listed=state.contractMode===0;
  $('expiry').hidden=!listed;
  $('customExpiry').hidden=listed;
  $('listedStrike').hidden=!listed;
  $('strike').hidden=listed;
  $('marketQuote').hidden=!listed;
  const contract=activeCatalogContract();
  $('contractSymbol').textContent=listed?
    (contract?.contract_symbol||'Unavailable'):'Custom contract';
}

async function requestMarket(refresh=false){
  if(productDesk.current!=='european')return requestProductPrice(refresh);
  if(isManual()){await requestPrice();return}
  const id=++state.catalogId,loadingSymbol=ticker();
  state.loading=true;
  state.message='Resolving market snapshot…';
  $('expiry').disabled=true;
  $('listedStrike').disabled=true;
  $('expiry').innerHTML='<option>Loading expiries…</option>';
  $('listedStrike').innerHTML='<option>Loading strikes…</option>';
  render();
  try{
    const response=await fetch('/api/european/contracts',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({ticker:loadingSymbol,refresh})
    });
    const data=await response.json();
    if(id!==state.catalogId)return;
    if(!response.ok)throw Error(data.detail);
    state.catalog=data;
    populateCatalog();
    $('expiry').disabled=false;
    $('listedStrike').disabled=false;
    state.loading=false;
    const pricing=requestPrice(false);
    followEquity(loadingSymbol,refresh);
    await pricing;
  }catch(error){
    if(id!==state.catalogId)return;
    state.loading=false;state.result=null;state.message=error.message;
    $('expiry').disabled=false;
    $('listedStrike').disabled=false;
    render();
  }
}

function populateCatalog(){
  const catalog=state.catalog;
  if(!catalog)return;
  const current=$('expiry').value;
  const options=catalog.expiries||[];
  if(!options.length&&state.contractMode===0){
    $('expiry').innerHTML='<option>No listed expiries</option>';
    $('listedStrike').innerHTML='<option>No listed strikes</option>';
    $('marketQuote').textContent='No listed option chain is available; switch to Custom.';
    return;
  }
  $('expiry').innerHTML=options.map(x=>'<option value="'+x.date+'" data-days="'+x.days+'">'+x.date+' · '+x.days+'d</option>').join('');
  const selected=options.find(x=>x.date===current)||catalog.default_expiry;
  if(selected){$('expiry').value=selected.date;setValue('days',selected.days)}
  updateStrikes();
}
function updateStrikes(){
  if(!state.catalog)return;
  const expiry=$('expiry').value,side=selectedSide();
  const contracts=(state.catalog.contracts||[]).filter(x=>x.expiry===expiry&&x.side===side);
  if(!contracts.length){
    $('listedStrike').innerHTML='<option>No strikes for this side</option>';
    $('marketQuote').textContent='No exact listed contracts for this expiry and side.';
    $('contractSymbol').textContent='Unavailable';
    return;
  }
  const current=+$('listedStrike').value;
  $('listedStrike').innerHTML=contracts.map(x=>'<option value="'+x.strike+'">'+fmt(x.strike,2)+'</option>').join('');
  const nearest=contracts.reduce((best,x)=>
    !best||Math.abs(x.strike-state.catalog.spot)<Math.abs(best.strike-state.catalog.spot)?x:best,null);
  if(contracts.find(x=>x.strike===current))$('listedStrike').value=current;
  else if(nearest)$('listedStrike').value=nearest.strike;
  updateListedQuote();
}
function updateListedQuote(){
  const contract=activeCatalogContract();
  if(!contract){
    $('marketQuote').textContent='No exact listed contract';
    $('contractSymbol').textContent='Unavailable';
    return;
  }
  $('contractSymbol').textContent=contract.contract_symbol||'Unavailable';
  const lastTrade=Date.parse(contract.quote_timestamp);
  const age=Date.now()-lastTrade;
  $('marketQuote').innerHTML='Bid '+premium(contract.bid)+' / Ask '+premium(contract.ask)+
    '<br>Mid '+premium(contract.mid)+' · Vol '+fmt(contract.volume,0)+' · OI '+fmt(contract.open_interest,0)+
    '<br><small>American-style reference<br>Last trade · '+(Number.isFinite(lastTrade)?dateText(contract.quote_timestamp):'Unavailable')+'</small>'+
    (contract.liquidity_warning?' <span class="warn-small" title="Bid/ask spread exceeds the snapshot liquidity threshold.">⚠ Wide spread</span>':'')+
    (age>15*60*1000?' <span class="warn-small" title="Trade age does not establish bid or ask freshness.">Last trade over 15 min ago</span>':'');
}
function activeCatalogContract(){
  if(!state.catalog||state.contractMode!==0)return null;
  const strike=+$('listedStrike').value,expiry=$('expiry').value,side=selectedSide();
  return state.catalog.contracts.find(x=>x.expiry===expiry&&x.side===side&&Math.abs(x.strike-strike)<1e-8)||null;
}

function scheduleMarket(){
  clearTimeout(scheduleMarket.timer);
  scheduleMarket.timer=setTimeout(()=>requestMarket(false),350);
}
function schedulePrice(){
  clearTimeout(schedulePrice.timer);
  schedulePrice.timer=setTimeout(()=>requestPrice(false),400);
}

function ticketPayload(refresh=false){
  const manual=isManual()?{
    spot:read('spot'),rate:read('rate')/100,
    dividend_yield:read('dividend_yield')/100,vol:read('vol')/100
  }:null;
  const overrides={};
  if(!isManual()){
    if(state.overrides.has('spot'))overrides.spot=read('spot');
    if(state.overrides.has('rate'))overrides.rate=read('rate')/100;
    if(state.overrides.has('dividend_yield'))overrides.dividend_yield=read('dividend_yield')/100;
    if(state.overrides.has('vol'))overrides.vol=read('vol')/100;
  }
  return {
    ticker:ticker(),instrument:'european',
    contract_mode:state.contractMode===0?'listed':'custom',
    strike:selectedStrike(),expiry:selectedExpiry(),days:read('days'),
    option_type:selectedSide(),engine:$('engine').value,
    vol_model:isManual()?'manual':$('volModel').value,
    selection_mode:isManual()?'manual':$('selectionMode').value,
    manual,overrides,refresh,
    numerical:{
      paths:read('paths'),steps:read('steps'),time_steps:read('timeSteps'),
      space_steps:read('spaceSteps'),steps_per_day:read('stepsPerDay'),
      seed:read('seed'),mc_method:$('mcMethod').value
    },
    contracts:read('contracts'),multiplier:read('multiplier'),
    entry_premium:$('entry').value===''?null:
      ($('entry').dataset.auto==='true'&&state.exactEntry!==null?
        state.exactEntry:read('entry')),
    position:selectedPosition()
  };
}

async function requestPrice(refresh=false){
  if(productDesk.current!=='european')return requestProductPrice(refresh);
  state.comparison=null;
  const id=++state.requestId;
  state.loading=true;state.message=isManual()?'Pricing manual trade…':'Pricing snapshot trade…';state.result=null;render();
  try{
    const response=await fetch('/api/european',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(ticketPayload(refresh))
    });
    const payload=await response.json();
    if(id!==state.requestId)return;
    if(!response.ok)throw Error(Array.isArray(payload.detail)?payload.detail.map(x=>x.loc.at(-1)+' '+x.msg).join(' · '):payload.detail);
    if(!isManual()&&state.tab===0&&ticker()!==equitySymbol)followEquity(ticker());
    state.result=payload;state.loading=false;state.message='';
    if(!isManual()){
      const m=payload.inputs;
      if(!state.overrides.has('spot'))setValue('spot',m.spot,2);
      if(!state.overrides.has('vol'))setValue('vol',m.vol*100,2);
      if(!state.overrides.has('rate'))setValue('rate',m.rate*100,4);
      if(!state.overrides.has('dividend_yield'))setValue('dividend_yield',m.dividend_yield*100,2);
    }
    if(state.contractMode===0){
      setValue('strike',payload.strike);
      setValue('days',payload.days);
    }
    if(!state.entryLocked&&(!$('entry').value||$('entry').dataset.auto==='true')){
      setValue('entry',payload.position.entry_premium,4);
      $('entry').dataset.auto='true';
      state.exactEntry=payload.position.entry_premium;
    }
    $('forward').textContent=stock(payload.forward);
    $('discount').textContent=fmt(payload.discount_factor,6);
    $('marketSource').textContent=payload.sources?.volatility?.source||'Manual';
  }catch(error){
    if(id!==state.requestId)return;
    state.loading=false;state.result=null;state.message=error.message;
  }
  render();
}

function syncExpiryDate(){
  const option=$('expiry').selectedOptions[0];
  if(option)setValue('days',+option.dataset.days);
  updateStrikes();
  schedulePrice();
}
function syncCustomDate(){
  const value=$('customExpiry').value;
  if(!value)return;
  const today=new Date();today.setHours(0,0,0,0);
  const expiry=new Date(value+'T00:00:00');setValue('days',Math.max(1,Math.round((expiry-today)/86400000)));
  schedulePrice();
}
function syncCustomDays(){
  const days=read('days');
  if(state.contractMode!==1||!days)return;
  const date=new Date();date.setHours(0,0,0,0);date.setDate(date.getDate()+days);
  $('customExpiry').value=date.toISOString().slice(0,10);
}

const deskIcons=[
  'M3 4v16h18 M6 15l5-6 4 3 6-8',
  'M2 12h4l3-9 5 18 4-12 2 3h2',
  'M3 20h18 M6 16v-5 M12 16V4 M18 16V8',
  'M12 2l8 3v6c0 5-4 9-8 11-4-2-8-6-8-11V5z M8 11l3 3 5-6',
  'M3 4v16h18 M6 8h4v5H6z M11 5h4v3h-4z M16 10h4v7h-4z',
  'M5 3v4m0 9v5M3 7h4v9H3z M12 3v2m0 7v9M10 5h4v7h-4z M19 3v8m0 7v3M17 11h4v7h-4z'
];
deskIcons[-1]='M3 10l9-8 9 8v11h-7v-7h-4v7H3Z';
function deskTab(name,i){
  const active=i===state.tab;
  return '<button class="'+(active?'on':'')+'" aria-pressed="'+active+'" onclick="state.tab='+i+';render()">'+
    '<svg aria-hidden="true" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"><path d="'+deskIcons[i]+'"/></svg>'+name+'</button>';
}
function render(){
  setupButtons();
  $('pinTrade').hidden=productDesk.current!=='european';
  $('refresh').hidden=isManual();
  updateManualAvailability();
  $('nav').innerHTML=deskTab('Home',-1)+tabs.map((name,i)=>[0,1,4].includes(i)?deskTab(name,i):'').join('');
  $('main').hidden=state.tab===2||state.tab===3||state.tab===4||state.tab===5;
  $('volatilityLab').hidden=state.tab!==1;
  $('riskAnalytics').hidden=state.tab!==2;
  $('pnlAttribution').hidden=state.tab!==4;
  $('valuationControl').hidden=state.tab!==3;
  $('welcome').hidden=state.tab!==-1;
  if(state.tab===-1){$('main').hidden=true;return}
  if(state.tab===1){
    if(!volLab.ticker)volLab.ticker=ticker();
    showVolatilityLab();
    return;
  }
  if(state.tab===2){
    showRiskAnalytics();
    return;
  }
  if(state.tab===3){
    showValuationControl();
    return;
  }
  if(state.tab===4){
    showPnlAttribution();
    return;
  }
  $('main').hidden=false;
  $('title').textContent=state.tab?tabs[state.tab]:'European option';
  $('crumb').textContent=state.tab?'European option':'Vanilla';
  if(state.tab===5)return;
  if(productDesk.current!=='european'){
    $('title').textContent=state.tab?
      tabs[state.tab]:
      productDesk.configs[productDesk.current]?.label||'Equity product';
    $('crumb').textContent=productDesk.current==='autocallable'?'Structured notes':
      productDesk.configs[productDesk.current]?.label||'Equity product';
    renderRegistryResult();
    return;
  }
  document.querySelectorAll('.restore').forEach(x=>x.hidden=isManual());
  $('listedStrike').disabled=state.contractMode!==0;
  $('strike').disabled=state.contractMode===0;
  $('refresh').hidden=isManual();
  syncContractMode();
  inputKeys.forEach(key=>$(key).readOnly=false);
  $('output').classList.toggle('loading',state.loading);
  if(state.loading||!state.result){
    $('output').innerHTML=state.message?
      '<div class="'+(state.loading?'warn-small':'error')+'">'+escapeHtml(state.message)+'</div>':
      '<section><p class="muted">Select a ticket to begin.</p></section>';
    return;
  }
  const r=state.result;
  $('source').textContent=(isManual()?'Manual · No network request':[
    r.loaded?'Loaded '+dateText(r.loaded):'Snapshot loaded',
    r.as_of?'Market date '+dateText(r.as_of):'Market date unavailable',
    r.quote_timestamps?.option_chain?'Chain timestamp '+dateText(r.quote_timestamps.option_chain):null
  ].filter(Boolean).join(' · '));
  if(state.tab===0)renderPricing();
  else if(state.tab===1)renderVolatility();
  else if(state.tab===2)renderRisk();
  else renderValuation();
}

function warningIndicators(warnings,result=null){
  const items=[...(warnings||[])];
  const rateSource=result?.sources?.rate?.source||'';
  if(rateSource.includes('extrapolated')&&!items.some(x=>x.toLowerCase().includes('extrapolat'))){
    items.push('Rate '+percent(result.inputs.rate,4)+' was extrapolated using the snapshot endpoint tenor; requested maturity '+result.days+' days.');
  }
  return items.map(w=>'<span class="warn-small" tabindex="0" title="'+escapeHtml(w)+'">⚠ '+escapeHtml(w.includes('rate')||w.includes('Rate')?'Rate extrapolated':'Calculation warning')+'</span>').join(' ');
}
function summaryMetrics(r){
  const q=r.quote_details,p=r.position;
  let statusClass=r.spread_status==='Inside spread'?'green':r.spread_status==='No comparable quote'?'':'red';
  return metrics([
    ['Model fair value',premium(r.price),'per share · '+engineLabels[r.engine],'green'],
    ['Market bid / ask',q?premium(q.bid)+' / '+premium(q.ask):'—',q?'American-style reference':'Unavailable',''],
    ['Market midpoint',q?premium(q.mid):'—',q?'Listed reference':'Unavailable',''],
    ['Model − midpoint',r.model_minus_mid===null?'—':premium(r.model_minus_mid),r.spread_status,statusClass]
  ]);
}
function positionSummary(r){
  const p=r.position;return metrics([
    ['Position market value',position(p.position_market_value),'contracts × multiplier'],
    ['Break-even',p.break_even<0?'None':stock(p.break_even),'At expiry'],
    ['Premium '+(state.position?'received':'paid'),position(p.premium_paid_or_received),'Position level'],
    ['Runtime',fmt(r.runtime_ms,2)+' ms',r.standard_error===null?'Deterministic':'SE '+fmt(r.standard_error,6)]
  ]);
}
function greekDisplay(total=false){
  const r=state.result,g=total?r.position_greeks:r.greeks;
  return metrics([
    ['<b>Δ</b> Delta',fmt(g.delta,4),total?'position':'per $1 spot'],
    ['<b>Γ</b> Gamma',fmt(g.gamma,6),total?'position':'per $1²'],
    ['<b>ν</b> Vega',fmt(g.vega,4),total?'position':'per 1 vol point'],
    ['<b>Θ</b> Theta',fmt(g.theta,4),total?'position':'per calendar day'],
    ['<b>ρ</b> Rho',fmt(g.rho,6),total?'position':'per 1 bp']
  ],'greeks')+
  '<small class="note">'+r.greek_method+'. '+(total?'Position Greeks include side, contracts and multiplier.':'Values are signed per share.')+'</small>';
}
function secondaryMetrics(r){
  const p=r.position;
  return metrics([
    ['Intrinsic',premium(r.intrinsic),'per share'],
    ['Time value',premium(r.time_value),'per share'],
    ['Forward',stock(r.forward),'ACT/365 carry'],
    ['Discount factor',fmt(r.discount_factor,6),'risk-free']
  ])+metrics([
    ['Moneyness',r.moneyness,'Spot vs strike'],
    ['Log-forward moneyness',fmt(r.log_forward_moneyness,6),'ln(K/F)'],
    ['Maximum profit',p.maximum_profit_unlimited?'Unlimited':position(p.maximum_profit),'Position'],
    ['Maximum loss',p.maximum_loss_unlimited?'Unlimited':position(p.maximum_loss),'Position']
  ]);
}

function renderPricing(){
  const r=state.result;
  let html=warningIndicators(r.warnings||[],r);
  html+=summaryMetrics(r);
  if(state.pinned)html+=tradeComparisonTable();
  html+=chart('Interactive payoff & P&L','Current model','Expiry payoff')+greekDisplay(state.positionView===1);
  html+=markCheck(r)+comparisonSection();
  html+='<details><summary>Position and valuation details</summary>'+positionSummary(r)+secondaryMetrics(r)+'</details>'+diagnosticsPanel();
  if(r.market_diagnostics)html+='<details><summary>Market data and curves</summary>'+marketDataDiagnostics(r.market_diagnostics)+'</details>';
  $('output').innerHTML=html;
  bindMark(r);chartSetup();
  comparisonSetup();
  $('runDiagnostics')?.addEventListener('click',runEuropeanDiagnostics);
  $('runIndependentValidation')?.addEventListener('click',runIndependentValidation);
  if(r.market_diagnostics)$('output').lastElementChild.ontoggle=e=>{if(e.target.open)drawMarketDataDiagnostics($('output'),r.market_diagnostics)};
}

async function runEuropeanDiagnostics(){
  const button=$('runDiagnostics'),target=$('diagnosticsOutput');
  button.disabled=true;button.textContent='Running…';target.textContent='Computing diagnostics…';
  try{
    const response=await fetch('/api/equity/european/diagnostics',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(ticketPayload(false))
    });
    const data=await response.json();
    if(!response.ok)throw Error(data.detail);
    renderDiagnostics(data,target);
  }catch(error){target.innerHTML='<div class="error">'+escapeHtml(error.message)+'</div>'}
  finally{button.disabled=false;button.textContent='Run Diagnostics'}
}
function renderVolatility(){
  const r=state.result,forward=r.forward,K=r.strike;
  let html=warningIndicators(r.warnings||[],r)+metrics([
    ['Ticket IV',percent(r.inputs.vol,4),r.model],
    ['Forward',stock(forward),r.days+' days'],
    ['Carry',percent(r.inputs.rate-r.inputs.dividend_yield,4),'Rate − yield'],
    ['Chain rows',fmt(r.smile.length,0),'Exact tenor']
  ]);
  html+=table('Observed smile',['Strike','Side','Mid IV','Log-forward moneyness'],
    r.smile.map(([k,side,v])=>[stock(k),side,percent(v,4),fmt(Math.log(k/forward),6)]),
    r.smile.length?'Original snapshot IV calibration rows.':'No rows at this exact maturity.');
  $('output').innerHTML=html;
}
function renderRisk(){
  const r=state.result;
  let html=warningIndicators(r.warnings||[],r)+greekDisplay(state.positionView===1);
  html+=metrics([
    ['Position delta',fmt(r.position_greeks.delta,4),'shares-equivalent'],
    ['Delta hedge',fmt(-r.position_greeks.delta,4),'shares to trade'],
    ['Position vega',position(r.position_greeks.vega),'+1 vol point'],
    ['Position theta',position(r.position_greeks.theta),'1 calendar day']
  ]);
  const iv=[5,2,0,-2,-5];
  html+=table('Frozen-IV risk stress · current model',['IV / Spot','−10%','−5%','0%','+5%','+10%'],
    r.stress_position.map((row,i)=>[iv[i]+' pts',...row.map(x=>x===null?'—':position(x))]),
    'Stress P&L is computed in Python. IV shocks are volatility points; spot shocks are relative.');
  $('output').innerHTML=html;
}
function renderValuation(){
  const r=state.result,q=r.quote_details;
  let html=warningIndicators(r.warnings||[],r)+summaryMetrics(r);
  html+=table('Valuation controls',['Check','Value','Result'],[
    ['Put–call parity residual',fmt(r.parity??0,8),Math.abs(r.parity??0)<1e-5?'Pass':'Review'],
    ['Market comparison',q?premium(r.model_minus_mid):'—',r.spread_status],
    ['Selected method',r.engine,r.chart_methodology]
  ],'Listed option quotes are American-style references and are not pure model-error diagnostics.');
  html+=table('Resolved inputs',['Input','Value','Source'],[
    ['Spot',stock(r.inputs.spot),r.sources.spot?.source||'Unavailable'],
    ['Rate',percent(r.inputs.rate,4),r.sources.rate?.source||'Unavailable'],
    ['Dividend yield',percent(r.inputs.dividend_yield,2),r.sources.dividend_yield?.source||'Unavailable'],
    ['IV',percent(r.inputs.vol,2),r.sources.volatility?.source||'Unavailable']
  ]);
  html+=table('Timing',['Field','Value'],[
    ['Market valuation date',dateText(r.as_of)],
    ['Snapshot retrieval',dateText(r.loaded)],
    ['Contract last trade',q?.last_trade?dateText(q.last_trade):'Unavailable']
  ]);
  if(r.heston)html+=table('Heston Calibration',['Parameter','Value'],[
    ...Object.entries(r.heston.parameters).map(([key,value])=>[key,fmt(value,8)]),
    ['Feller condition',r.heston.feller_ok?'Pass':'Review']
  ]);
  html+=markCheck(r)+comparisonSection();
  $('output').innerHTML=html;
  comparisonSetup();
}

function comparisonSection(){
  let html='<section><div class="row"><div><h2>Model Comparison</h2><small>'+
    (isManual()?'Available in Snapshot mode.':'Runs on demand using the same market snapshot and contract.')+
    '</small></div><button class="secondary" id="runComparison" '+(isManual()?'disabled':'')+'>Run Comparison</button></div>';
  if(state.comparison){
    html+='<div class="scroll"><table class="compare-table"><tr><th>Engine</th><th>Vol model</th><th>Price</th><th>Difference vs reference</th><th>Standard error</th><th>95% CI</th><th>Runtime</th><th>Status</th></tr>';
    html+=state.comparison.rows.map(row=>'<tr><td>'+escapeHtml(row.name)+'</td><td>'+escapeHtml(row.vol_model)+'</td><td>'+ (row.price===null?'—':premium(row.price))+'</td><td>'+ (row.difference===null?'—':premium(row.difference))+'</td><td>'+ (row.standard_error===null?'—':fmt(row.standard_error,6))+'</td><td>'+ (row.ci95?premium(row.ci95[0])+' – '+premium(row.ci95[1]):'—')+'</td><td>'+fmt(row.runtime_ms,2)+' ms</td><td class="'+row.status+'">'+escapeHtml(row.status==='failed'?row.error:row.status)+'</td></tr>').join('');
    html+='</table></div>'+warningIndicators(state.comparison.warnings||[]);
  }
  return html+'</section>';
}
function comparisonSetup(){
  $('runComparison')?.addEventListener('click',async()=>{
    const version=state.requestId;const button=$('runComparison');button.disabled=true;button.textContent='Running comparison…';
    try{
      const response=await fetch('/api/european/compare',{method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({ticket:ticketPayload(false),tolerance:.02})});
      const data=await response.json();
      if(!response.ok)throw Error(data.detail);
      if(version!==state.requestId||!button.isConnected)return;state.comparison=data;render();
    }catch(error){if(button.isConnected)button.parentNode.append(document.createTextNode(error.message))}
    button.disabled=false;button.textContent='Run Comparison';
  });
}

function tradeComparisonTable(){
  const now=state.result,current=tradeSnapshot(now),rows=[state.pinned,current];
  return table('Trade comparison',['Scenario','Spot','IV','Fair value','Delta','Position P&L'],
    rows.map((x,i)=>[(i?'Current · ':'Pinned · ')+x.desc,stock(x.spot),percent(x.iv,2),premium(x.value),fmt(x.delta,4),position(x.pnl)]));
}
function tradeSnapshot(r){
  return {desc:ticker()+' '+selectedPosition()+' '+r.strike+' '+selectedSide()+' · '+r.days+'d',
    spot:r.inputs.spot,iv:r.inputs.vol,value:r.price,delta:r.greeks.delta,pnl:r.position.position_pnl};
}
function pinTrade(){
  if(!state.result)return;
  state.pinned=state.pinned?null:tradeSnapshot(state.result);render();
}

async function addCurrentToPortfolio(){
  if(productDesk.current==='european'?!state.result||state.loading:productDesk.result?.price==null)return alert('Price the trade first.');
  try{
    const portfolios=await riskJson(await fetch('/api/portfolios'));
    let portfolio=portfolios[0];
    if(!portfolio){
      const name=prompt('Portfolio name','Default Portfolio')?.trim();
      if(!name)return;
      portfolio=await riskJson(await fetch('/api/portfolios',{
        method:'POST',headers:{'Content-Type':'application/json'},
        body:JSON.stringify({name,currency:'USD'})
      }));
    }else if(portfolios.length>1){
      const choice=prompt(
        'Portfolio name or ID:\n'+portfolios.map(x=>x.name+' — '+x.portfolio_id).join('\n'),
        portfolio.portfolio_id
      );
      if(!choice?.trim())return;
      const matches=portfolios.filter(x=>x.portfolio_id===choice.trim()||x.name===choice.trim());
      if(matches.length!==1)throw Error('Choose a unique portfolio ID.');
      portfolio=matches[0];
    }
    const product=productDesk.current||'european';
    const payload=product==='european'?ticketPayload(false):productPayload();
    const response=await fetch('/api/portfolios/'+encodeURIComponent(portfolio.portfolio_id)+'/trades/from-product-ticket',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({product_id:product,ticket:payload})
    });
    const trade=await riskJson(response);
    alert('Added '+trade.instrument+' trade '+trade.trade_id+' to '+portfolio.name+'.');
  }catch(error){
    alert('Could not add trade: '+error.message);
  }
}

function chartSetup(){
  buttons('chartControls',['P&L','Value'],state.view,i=>state.view=i);
  buttons('rangeControls',['±10%','±20%','±40%','±60%'],[10,20,40,60].indexOf(state.range),i=>state.range=[10,20,40,60][i]);
  const fractions=[0,.25,.5,.75,1],names=['Today','25% elapsed','50% elapsed','75% elapsed','Expiry'];
  const controls=document.createElement('select');
  controls.innerHTML=names.map((x,i)=>'<option value="'+fractions[i]+'" '+(state.horizon===i?'selected':'')+'>'+x+'</option>').join('');
  controls.onchange=()=>{state.horizon=controls.selectedIndex;render()};
  controls.id='plotTime';controls.setAttribute('aria-label','Payoff horizon');
  $('chartControls').append(controls);
  const scale=document.createElement('select');
  scale.innerHTML='<option value="0">Per share</option><option value="1">Total position</option>';
  scale.value=String(state.positionView);
  scale.onchange=()=>{state.positionView=+scale.value;render()};
  scale.id='plotScale';scale.setAttribute('aria-label','Payoff units');
  $('chartControls').append(scale);
  drawChart();
}
function drawChart(){
  const r=state.result,fraction=[0,.25,.5,.75,1][state.horizon];
  const rows=r.curve[String(fraction)]||r.curve[Number(fraction).toFixed(1)]||
    Object.values(r.curve)[state.horizon];
  const lo=r.inputs.spot*(1-state.range/100),hi=r.inputs.spot*(1+state.range/100);
  const points=rows.filter(x=>x.spot>=lo&&x.spot<=hi);
  const isPosition=state.positionView===1;
  const currentKey=state.view?'value'+(isPosition?'_position':''):'pnl'+(isPosition?'_position':'');
  const expiryKey=state.view?'expiry_payoff'+(isPosition?'_position':''):'expiry_pnl'+(isPosition?'_position':'');
  const el=$('plot'),W=el.clientWidth,H=el.clientHeight||320,L=66,B=H-31,U=25;
  const values=points.flatMap(x=>[x[currentKey],x[expiryKey]]);
  let min=Math.min(...values,0),max=Math.max(...values,0),pad=(max-min)*.08||1;min-=pad;max+=pad;
  const X=x=>L+(W-L-18)*(x-lo)/(hi-lo),Y=y=>U+(B-U)*(max-y)/(max-min),zero=Y(0);
  let svg='<svg role="img" aria-label="European option payoff chart" viewBox="0 0 '+W+' '+H+'">';
  for(let i=0;i<=5;i++){const y=min+(max-min)*i/5;svg+='<line x1="'+L+'" y1="'+Y(y)+'" x2="'+(W-18)+'" y2="'+Y(y)+'" stroke="#294258"/><text x="'+(L-8)+'" y="'+(Y(y)+4)+'" fill="#b8cadd" font-size="12" text-anchor="end">'+position(y)+'</text>'}
  for(let i=0;i<=5;i++){const x=lo+(hi-lo)*i/5;svg+='<text x="'+X(x)+'" y="'+(H-8)+'" fill="#b8cadd" font-size="12" text-anchor="middle">'+Math.round(x)+'</text>'}
  const path=key=>'M'+points.map(x=>X(x.spot)+','+Y(x[key])).join(' L');
  const area=path(currentKey)+' L'+X(points.at(-1).spot)+','+zero+' L'+X(points[0].spot)+','+zero+'Z';
  svg+='<defs><clipPath id="positiveArea"><rect x="'+L+'" y="'+U+'" width="'+(W-L-18)+'" height="'+Math.max(0,zero-U)+'"/></clipPath><clipPath id="negativeArea"><rect x="'+L+'" y="'+zero+'" width="'+(W-L-18)+'" height="'+Math.max(0,B-zero)+'"/></clipPath></defs>';
  svg+='<path d="'+area+'" clip-path="url(#positiveArea)" fill="#48dfb6" opacity=".16"/><path d="'+area+'" clip-path="url(#negativeArea)" fill="#ed7982" opacity=".16"/><line x1="'+L+'" y1="'+zero+'" x2="'+(W-18)+'" y2="'+zero+'" stroke="#71879a"/>';
  svg+='<path d="'+path(currentKey)+'" fill="none" stroke="#56e6c4" stroke-width="2.8"/>';
  svg+='<path d="'+path(expiryKey)+'" fill="none" stroke="#ffbd6d" stroke-width="2.3" stroke-dasharray="7 5"/>';
  const spotX=X(r.inputs.spot),strikeX=X(r.strike),beX=X(r.position.break_even);
  svg+='<line x1="'+spotX+'" y1="'+U+'" x2="'+spotX+'" y2="'+B+'" stroke="#fff" stroke-dasharray="4 4"/>';
  svg+='<line x1="'+strikeX+'" y1="'+U+'" x2="'+strikeX+'" y2="'+B+'" stroke="#91a8bb" stroke-dasharray="2 4"/>';
  if(beX>=L&&beX<=W-18)svg+='<line x1="'+beX+'" y1="'+U+'" x2="'+beX+'" y2="'+B+'" stroke="#ed8b9a" stroke-dasharray="7 3"/>';
  svg+='<g id="cursor"></g></svg>';
  el.innerHTML=svg+'<div hidden class="tip" id="tip"></div>';
  $('axis').textContent=(isPosition?'Position':'Per share')+' · '+r.chart_methodology+' · '+points[0].remaining_days.toFixed(0)+' remaining days';
  el.onpointermove=event=>{
    const rect=el.getBoundingClientRect(),px=Math.max(L,Math.min(W-18,event.clientX-rect.left));
    const nearest=points.reduce((best,x)=>!best||Math.abs(X(x.spot)-px)<Math.abs(X(best.spot)-px)?x:best,null);
    $('cursor').innerHTML='<line x1="'+px+'" y1="'+U+'" x2="'+px+'" y2="'+B+'" stroke="white" stroke-dasharray="2 3"/>';
    const tip=$('tip');tip.hidden=false;
    tip.innerHTML='<b>Underlying '+stock(nearest.spot)+'</b><br>Model '+position(nearest[currentKey])+'<br>Expiry '+position(nearest[expiryKey])+'<br>Remaining '+fmt(nearest.remaining_days,0)+' days';
    tip.style.left=Math.max(0,px>W/2?px-tip.offsetWidth-10:px+8)+'px';
  };
  el.onpointerleave=()=>{$('cursor').innerHTML='';$('tip').hidden=true};
}

function saveCsv(){
  if(productDesk.current!=='european'){
    const r=productDesk.result;if(!r)return;
    const rows=[['Product',productDesk.current],['Price',r.price],['Standard error',r.standard_error],...Object.entries(r.greeks||{})];
    downloadText('FoMo-'+productDesk.current+'.csv',rows.map(([key,v])=>key+',"'+(v??'')+'"').join('\n'));return;
  }
  if(!state.result)return;
  const r=state.result,p=r.position;
  const rows=[
    ['Field','Value'],['Instrument','European Option'],['Ticker',ticker()],['Side',selectedSide()],
    ['Position',selectedPosition()],['Spot',r.inputs.spot],['Strike',r.strike],['Days',r.days],
    ['Rate',r.inputs.rate],['Dividend yield',r.inputs.dividend_yield],['Volatility',r.inputs.vol],
    ['Model price',r.price],['Entry',p.entry_premium],['Contracts',r.contracts],['Multiplier',r.multiplier],
    ['Position value',p.position_market_value],['Position P&L',p.position_pnl],
    ...Object.entries(r.greeks).map(([k,v])=>[k,v])
  ];
  const blob=new Blob([rows.map(row=>row.map(x=>String(x).includes(',')?'"'+x+'"':x).join(',')).join('\n')],{type:'text/csv'});
  const a=document.createElement('a');a.download='FoMo-'+ticker()+'.csv';a.href=URL.createObjectURL(blob);a.click();
  setTimeout(()=>URL.revokeObjectURL(a.href),500);
}
function resetDesk(){
  state.kind=0;state.position=0;state.marketMode=0;state.contractMode=0;state.result=null;state.pinned=null;state.comparison=null;
  state.entryLocked=false;state.overrides.clear();$('entry').value='';$('entry').dataset.auto='false';
  $('symbol').value='AMZN';$('days').value=30;$('contracts').value=1;$('multiplier').value=100;
  $('instrument').value='european';switchInstrument('european');
}

async function init(){
  await loadConfiguration();
  setupButtons();
  $('symbol').value='AMZN';$('days').value=30;
  $('instrument').onchange=()=>{
    state.result=null;
    productDesk.result=null;
    switchInstrument($('instrument').value);
  };
  $('engine').onchange=()=>{if(productDesk.current==='european')updateModels();else updateNumericalVisibility();schedulePrice()};
  $('engine').addEventListener('change',()=>{$('selectionMode').value='manual'});
  $('volModel').onchange=()=>{$('selectionMode').value='manual';schedulePrice()};
  $('selectionMode').onchange=schedulePrice;
  $('expiry').onchange=syncExpiryDate;
  $('customExpiry').onchange=syncCustomDate;
  $('listedStrike').onchange=()=>{state.entryLocked=false;setValue('entry',null);updateListedQuote();schedulePrice()};
  $('strike').oninput=()=>{state.entryLocked=false;setValue('entry',null);schedulePrice()};
  $('symbol').oninput=()=>{state.overrides.clear();state.entryLocked=false;setValue('entry',null);scheduleMarket()};
  $('days').oninput=()=>{syncCustomDays();state.entryLocked=false;setValue('entry',null);schedulePrice()};
  ['contracts','multiplier','paths','steps','timeSteps','spaceSteps','stepsPerDay','seed','mcMethod'].forEach(id=>$(id).oninput=schedulePrice);
  $('entry').oninput=()=>{state.entryLocked=true;state.exactEntry=null;$('entry').dataset.auto='false';schedulePrice()};
  $('resetEntry').onclick=()=>{
    state.entryLocked=false;$('entry').dataset.auto='true';$('entry').value='';
    if(state.result){
      const fresh=state.result.quote_details?.mid??state.result.price;
      setValue('entry',fresh,4);
      state.exactEntry=fresh;
      requestPrice();
    }else requestPrice();
  };
  inputKeys.forEach(key=>{
    $(key).oninput=()=>{state.overrides.add(key);schedulePrice()};
  });
  document.querySelectorAll('.restore').forEach(button=>{
    button.onclick=()=>{
      state.overrides.delete(button.dataset.restore);
      requestPrice();
    };
  });
  $('reprice').onclick=()=>requestPrice(false);
  syncContractMode();
  requestMarket(false);
}
window.onresize=()=>{if(state.result&&state.tab===0)drawChart()};
init();
