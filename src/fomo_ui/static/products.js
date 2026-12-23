const productDesk={
  configs:{},
  current:'european',
  result:null,
  loading:false,
  message:'',
  requestId:0
};

function configureProducts(payload){
  (payload.products||[]).forEach(product=>productDesk.configs[product.id]=product);
}

function updateManualAvailability(){
  const manualButton=$('marketMode')?.querySelectorAll('button')[1];
  const unsupported=['basket','variance','autocallable','convertible'].includes(productDesk.current);
  if(!manualButton)return;
  manualButton.disabled=unsupported;
  manualButton.title=unsupported?
    'Full manual mode is not available; use individual market overrides.':'';
}

function switchInstrument(productId){
  clearTimeout(productDesk.fieldTimer);clearTimeout(productDesk.tickerTimer);
  productDesk.requestId++;
  state.requestId++;
  state.catalogId++;
  for(const id of ['forward','discount','marketSource'])$(id).textContent='—';
  productDesk.current=productId;
  const european=productId==='european';
  const contract=document.querySelector('aside details');
  const productFields=$('productFields');
  if(productId==='european')$('entry').value='';
  $('output').classList.remove('loading');
  state.comparison=null;
  $('selectionMode').value='standard';
  if(european){
    $('engine').innerHTML=Object.keys(state.products.engine_models).map(x=>'<option value="'+x+'">'+engineLabels[x]+'</option>').join('');
    $('volModel').disabled=false;
    updateModels();
    contract.hidden=false;
    productFields.hidden=true;
    productFields.innerHTML='';
    state.result=null;
    requestMarket(false);
    return;
  }
  contract.hidden=true;
  productFields.hidden=false;
  const config=productDesk.configs[productId];
  const inherited={
    strike:selectedStrike(),
    days:read('days'),
    option_type:selectedSide()
  };
  const fields=config?.fields||[];
  productFields.innerHTML='<section><div class="row"><h2>'+escapeHtml(config.label)+' terms</h2>'+
    '<span class="badge">Python backend</span></div><div class="grid" id="dynamicProductFields">'+
    (config.multi_asset?'':'<label>Underlying<input id="productTicker" list="tickers" value="'+escapeHtml(ticker())+'" autocomplete="off"></label>')+
    fields.map(productField).join('')+'</div></section>';
  for(const field of fields){
    const input=productFields.querySelector('[data-field="'+field.name+'"]');
    if(input && field.default!=null)input.value=String(field.default);
    if(input&&field.name==='weights')input.placeholder='Blank for equal weights';
    if(input&&['coupon_rate','coupon','spread','strike_vol','knock_in','coupon_barrier','call_barrier'].includes(field.name))
      input.closest('label').firstChild.textContent+=' (decimal)';
    if(input&&field.required)input.closest('label').classList.add('needed');
  }
  const optional=[...productFields.querySelectorAll('[data-field]')].filter(el=>
    ['override_spots','override_yields','vols','remaining_variance','remaining_days','observed_prices','missed_coupons','past_fixings','correlation'].includes(el.dataset.field));
  if(optional.length){
    const more=document.createElement('details');more.innerHTML='<summary>History and overrides</summary><div class="grid"></div>';
    optional.forEach(el=>more.lastChild.append(el.closest('label')));$('dynamicProductFields').append(more);
  }
  if(productId==='autocallable'){
    const monitoring=productFields.querySelector('[data-field="monitoring"]');
    monitoring.addEventListener('change',syncAutocallMonitoring);
    syncAutocallMonitoring();
  }
  $('productTicker')?.addEventListener('input',()=>{
    clearTimeout(productDesk.tickerTimer);
    productDesk.tickerTimer=setTimeout(requestProductPrice,500);
  });
  document.querySelectorAll('[data-field]').forEach(element=>{
    element.addEventListener('input',()=>{
      clearTimeout(productDesk.fieldTimer);
      productDesk.fieldTimer=setTimeout(requestProductPrice,500);
    });
  });
  Object.entries(inherited).forEach(([name,value])=>{
    const element=document.querySelector('[data-field="'+name+'"]');
    if(element&&value!==null&&value!==undefined&&(element.value===''||name==='option_type'))element.value=value;
  });
  if(productId==='barrier'){
    const barrier=document.querySelector('[data-field="barrier"]');
    const spot=read('spot');
    if(barrier&&barrier.value===''&&spot)barrier.value=+(spot*.9).toFixed(2);
  }
  if(productId==='variance'){
    const strike=document.querySelector('[data-field="strike_vol"]');
    const vol=read('vol');
    if(strike&&strike.value===''&&vol)strike.value=+(vol/100).toFixed(4);
  }
  if(config.multi_asset){
    const tickers=document.querySelector('[data-field="tickers"]');
    if(tickers&&tickers.value==='')tickers.value=ticker();
  }
  $('engine').innerHTML=(config.engines||[]).map(engine=>
    '<option value="'+engine+'">'+engine.replaceAll('_',' ')+'</option>').join('');
  const source=$('volModel').value;
  const options=['svi','market_iv','linear'];
  $('volModel').innerHTML=options.map(key=>'<option value="'+key+'">'+modelLabels[key]+'</option>').join('');
  $('volModel').value=options.includes(source)?source:'svi';
  $('volModel').disabled=false;
  $('compatibility').textContent='Use the market inputs above to override the snapshot.';
  const manualUnsupported=['basket','variance','autocallable','convertible'].includes(productId);
  updateManualAvailability();
  if(manualUnsupported&&isManual()){
    state.marketMode=0;
    setupButtons();
  }
  productDesk.result=null;updateNumericalVisibility();
  requestProductPrice();
}

function productField(field){
  const value=field.default===undefined?'':field.default;
  const required=field.required?' required':'';
  if(field.type==='select'){
    return '<label>'+escapeHtml(field.label)+'<select data-field="'+field.name+'">'+
      field.options.map(option=>'<option value="'+option+'">'+option+'</option>').join('')+
      '</select></label>';
  }
  if(field.type==='boolean'||field.type==='tristate'){
    const options=field.type==='tristate'?
      '<option value="false">New / no prior touch</option><option value="true">Already touched</option><option value="">Unknown history</option>':
      '<option value="false">No</option><option value="true">Yes</option>';
    const html='<label>'+escapeHtml(field.label)+'<select data-field="'+field.name+'">'+options+'</select></label>';
    return html;
  }
  return '<label>'+escapeHtml(field.label)+'<input data-field="'+field.name+'" '+
    'type="'+(field.type==='number'?'number':'text')+'" value="'+escapeHtml(value)+'" step="any"'+required+'></label>';
}

function csvValue(raw,type){
  const values=String(raw||'').split(',').map(x=>x.trim()).filter(Boolean);
  if(type==='csv_text')return values.map(x=>x.toUpperCase());
  if(type==='csv_int')return values.map(Number);
  return values.map(Number);
}

function syncAutocallMonitoring(){
  if(productDesk.current!=='autocallable')return;
  const hit=document.querySelector('[data-field="already_hit"]');
  hit.disabled=document.querySelector('[data-field="monitoring"]').value==='maturity';
  if(hit.disabled)hit.value='false';
  hit.title=hit.disabled?'Protection is evaluated only at maturity.':'';
}

function productPayload(){
  syncAutocallMonitoring();
  const config=productDesk.configs[productDesk.current],payload={
    instrument:productDesk.current,
    engine:$('engine').value,
    vol_model:$('volModel').value,
    selection_mode:isManual()?'manual':$('selectionMode').value,
    refresh:false,
    overrides:{}
  };
  const missing=config.fields.filter(f=>f.required&&f.type==='number'&&
    !document.querySelector('[data-field="'+f.name+'"]').value.trim());
  if(missing.length)throw Error('Enter '+missing.map(f=>f.label.toLowerCase()).join(' and ')+' to price this trade.');
  for(const field of config.fields||[]){
    const element=document.querySelector('[data-field="'+field.name+'"]');
    if(!element)continue;
    const raw=element.value;
    if(field.type==='number'){
      if(raw==='')continue;
      payload[field.name]=+raw;
    }else if(field.type==='select'){
      payload[field.name]=raw;
    }else if(field.type==='boolean'){
      payload[field.name]=raw==='true';
    }else if(field.type==='tristate'){
      if(raw!=='')payload[field.name]=raw==='true';
    }else if(field.type==='matrix'){
      if(raw.trim())payload[field.name]=raw.split(';').map(row=>row.split(',').map(Number));
    }else{
      const parsed=csvValue(raw,field.type);
      if(parsed.length)payload[field.name]=
        field.name==='call_barrier'&&parsed.length===1?parsed[0]:parsed;
    }
  }
  if(payload.override_spots!==undefined){
    payload.overrides.spot=payload.override_spots;
    delete payload.override_spots;
  }
  if(payload.override_yields!==undefined){
    payload.overrides.dividend_yield=payload.override_yields;
    delete payload.override_yields;
  }
  const commonTicker=$('productTicker')?.value?.trim().toUpperCase()||ticker();
  if(config.multi_asset){
    payload.tickers=payload.tickers||[commonTicker];
    if(productDesk.current==='basket'){
      if(payload.weights&&payload.weights.length!==payload.tickers.length)
        throw Error('Enter one weight per ticker or clear all weights for equal weighting.');
      if(!payload.weights)
        payload.weights=payload.tickers.map(()=>1/payload.tickers.length);
    }
  }else{
    payload.ticker=commonTicker;
  }
  if(isManual()){
    payload.manual={
      spot:read('spot'),rate:read('rate')/100,
      dividend_yield:read('dividend_yield')/100,vol:read('vol')/100
    };
  }else{
    for(const name of ['spot','rate','dividend_yield','vol']){
      if(state.overrides.has(name)){
        payload.overrides[name]=['rate','dividend_yield','vol'].includes(name)?read(name)/100:read(name);
      }
    }
  }
  payload.numerical={
    paths:read('paths'),steps:read('steps'),time_steps:read('timeSteps'),
    space_steps:read('spaceSteps'),seed:read('seed')
  };
  payload.contracts=read('contracts');
  payload.multiplier=read('multiplier');
  payload.position=selectedPosition();
  payload.entry_premium=$('entry').value===''?null:read('entry');
  return payload;
}

async function requestProductPrice(refresh=false){
  if(productDesk.current==='european')return requestPrice();
  const id=++productDesk.requestId;
  productDesk.loading=true;productDesk.message='Pricing '+productDesk.current+'…';
  productDesk.result=null;render();
  try{
    const ticket=productPayload();ticket.refresh=refresh===true;productDesk.ticket=ticket;
    if(productDesk.current==='autocallable'&&!ticket.observation_days?.length)
      throw Error('Enter observation days in increasing order, for example 90,180,270,365.');
    const pending=fetch('/api/equity/'+productDesk.current,{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(ticket)
    });
    followEquity(ticket.ticker||ticket.tickers?.[0],ticket.refresh);
    const response=await pending;
    const payload=await response.json();
    if(id!==productDesk.requestId)return;
    if(!response.ok)throw Error(Array.isArray(payload.detail)?payload.detail.map(x=>x.msg).join(' · '):payload.detail);
    productDesk.result=payload;productDesk.loading=false;productDesk.message='';
    populateProductMarket(payload);
  }catch(error){
    if(id!==productDesk.requestId)return;
    productDesk.loading=false;productDesk.message=error.message;
  }
  render();
}

function populateProductMarket(result){
  const inputs=result.inputs||{};
  const forward=inputs.forward??inputs.forwards?.[0];
  $('forward').textContent=Number.isFinite(forward)?stock(forward):'—';
  $('discount').textContent=Number.isFinite(inputs.discount_factor)?fmt(inputs.discount_factor,6):'—';
  $('marketSource').textContent=inputs.vol_source||'—';
  const spot=inputs.spot??(inputs.spots||[])[0];
  const vol=inputs.vol??inputs.volatility??(inputs.volatilities||[])[0];
  const rate=inputs.rate;
  const q=inputs.dividend_yield??(inputs.dividend_yields||[])[0];
  if(!state.overrides.has('spot')&&spot!==undefined)setValue('spot',spot,2);
  if(!state.overrides.has('vol')&&vol!==undefined)setValue('vol',vol*100,2);
  if(!state.overrides.has('rate')&&rate!==undefined)setValue('rate',rate*100,4);
  if(!state.overrides.has('dividend_yield')&&q!==undefined)setValue('dividend_yield',q*100,2);
  $('source').textContent='Loaded '+(result.market_metadata?Object.keys(result.market_metadata).join(', '):ticker())+
    (inputs.maturity_days?' · '+inputs.maturity_days+'d'+(inputs.forwards?.length>1?' · first underlying':''):'')+' · '+(result.model||'market')+' · Python pricing';
}

function renderRegistryResult(){
  const r=productDesk.result;
  if(productDesk.loading||!r){
    $('output').innerHTML='<div class="'+(productDesk.loading?'warn-small':'error')+'">'+
      escapeHtml(productDesk.message||'Select a '+productDesk.current+' trade to begin.')+'</div>';
    return;
  }
  const warnings=[...(r.warnings||[]),...(r.validation?.warnings||[]),...(r.limitations||[])];
  let html=r.model_selection?.reason?
    '<span class="warn-small" tabindex="0" title="'+escapeHtml(r.model_selection.reason)+'">Model: '+
    escapeHtml(r.model_selection.engine||'selected')+' · '+escapeHtml(r.model_selection.mode)+'</span>':'';
  if(productDesk.current==='barrier' && productDesk.ticket.already_hit===false)html+='<p class="note">Assumes no prior touch. For an existing trade, verify Barrier history before using the value.</p>';
  if(r.price==null&&productDesk.current==='barrier')html+='<p>Fair value withheld. Set Barrier history to a known state. The payoff below shows conditional outcomes.</p>';
  if(r.price==null&&productDesk.current==='lookback')html+='<p>Enter the historical extreme to calculate a price. For a new trade use the initial spot.</p>';
  const notices=[...new Set(warnings.filter(Boolean))];
  const noteBlock=notices.length?'<details><summary class="warn-small">Model notes ('+notices.length+')</summary><ul>'+
    notices.map(text=>'<li>'+escapeHtml(text)+'</li>').join('')+'</ul></details>':'';
  if(state.tab===0){
    html+=productKpis(r)+payoffChart(r)+productGreeks(r)+genericChart(r);
    if(r.price!=null)html+=markCheck(r)+productComparison(r);
    const extra=productAnalytics(r);
    if(extra)html+='<details><summary>Valuation details and lifecycle</summary>'+extra+'</details>';
    html+=noteBlock+diagnosticsPanel();
  }else if(state.tab===1){
    html+=table('Market and volatility',['Input','Value','Source'],
      Object.entries(r.inputs||{}).map(([key,value])=>[key.replaceAll('_',' '),formatGeneric(value),sourceValue(r.sources,key)]));
  }else if(state.tab===2){
    html+=productGreeks(r)+table('Product validation',['Check','Result'],
      Object.entries(r.validation||r.analytics||{}).map(([key,value])=>[key.replaceAll('_',' '),formatGeneric(value)]));
  }else{
    html+=productKpis(r)+table('Product limitations',['Limitation'],(r.limitations||[]).map(value=>[escapeHtml(value)]))+
      table('Market metadata',['Ticker','Value'],Object.entries(r.market_metadata||{}).flatMap(([name,value])=>[[name,'As of '+dateText(value.as_of)]]));
  }
  $('output').innerHTML=html;
  $('runProductComparison')?.addEventListener('click',runProductComparison);
  $('runDiagnostics')?.addEventListener('click',runProductDiagnostics);
  $('runIndependentValidation')?.addEventListener('click',runIndependentValidation);
  bindMark(r);drawGenericChart();drawPayoff(r);
}

function diagnosticsPanel(){
  return '<details><summary>Valuation Diagnostics</summary><div class="grid"><div class="row">'+
    '<small>Optional traceability, validation and performance diagnostics run on demand.</small>'+
    '<button class="secondary" id="runDiagnostics">Run Diagnostics</button>'+
    '<button class="secondary" id="runIndependentValidation">Run Independent Validation</button></div>'+
    '<div id="diagnosticsOutput"></div></div></details>';
}

async function runProductDiagnostics(){
  const button=$('runDiagnostics'),output=$('diagnosticsOutput');
  button.disabled=true;button.textContent='Running…';output.textContent='Computing diagnostics…';
  try{
    const response=await fetch('/api/equity/'+productDesk.current+'/diagnostics',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify(productPayload())
    });
    const data=await response.json();
    if(!response.ok)throw Error(data.detail);
    renderDiagnostics(data,output);
  }catch(error){
    output.innerHTML='<div class="error">'+escapeHtml(error.message)+'</div>';
  }finally{
    button.disabled=false;button.textContent='Run Diagnostics';
  }
}

function renderDiagnostics(data,target){
  const status=data.status||{};
  let html=metrics([
    ['Market data',status.market_data||'NOT RUN','quality'],
    ['Calibration',status.calibration||'NOT RUN','quality'],
    ['Numerical',status.numerical||'NOT RUN','validation'],
    ['Reconciliation',status.market_reconciliation||'NOT RUN','market quote']
  ]);
  html+=table('Market Input Traceability',['Parameter','Value','Source','Timestamp','Treatment'],
    (data.market_trace||[]).map(row=>[row.parameter,formatGeneric(row.value),row.source,row.timestamp?dateText(row.timestamp):'—',row.treatment]));
  const vt=data.volatility_trace||{};
  html+=table('Volatility Traceability',['Field','Value'],[
    ['Model',vt.model||'—'],['Target days',vt.target_days??'—'],
    ['Target log-forward moneyness',vt.target_log_forward_moneyness??'—'],
    ['Final IV',vt.final_iv==null?'—':percent(vt.final_iv,4)],
    ['Observations',vt.observations?.length||0]
  ]);
  if(vt.svi?.length)html+=table('SVI Supporting Smiles',['Days','RMSE','Parameters'],vt.svi.map(row=>[
    row.days,row.rmse==null?'—':percent(row.rmse,4),escapeHtml(JSON.stringify(row.parameters))]));
  if(vt.svi?.length){
    html+='<section class="night"><h2>Observed IV and calibrated SVI</h2>'+
      '<div id="volTracePlot" class="plot"></div>'+
      '<small class="note">Observed observations and Python-generated SVI curves.</small></section>';
  }
  if(vt.heston)html+=table('Heston Calibration',['Field','Value'],[
    ['Parameters',escapeHtml(JSON.stringify(vt.heston.parameters))],
    ['Feller condition',vt.heston.feller?'PASS':'REVIEW'],
    ['Calibration checks',escapeHtml(JSON.stringify(vt.heston.calibration_checks||{}))]
  ]);
  html+=table('Independent Validation',['Test','Benchmark','Calculated','Error','Tolerance','Status'],
    (data.validation||[]).map(row=>[row.test,row.benchmark,formatGeneric(row.calculated),
      formatGeneric(row.error),formatGeneric(row.tolerance),row.status]));
  html+=table('Performance Diagnostics',['Stage','Runtime'],Object.entries(data.performance||{}).map(
    ([key,value])=>[key.replaceAll('_',' '),fmt(value,2)+' ms']));
  const mi=data.model_information||{};
  html+='<details><summary>Model Information</summary>'+table('Model Information',['Field','Value'],[
    ['Name',mi.name||'—'],['Selection reason',data.selection?.reason||'—'],
    ['Formulation',mi.formulation||'—'],['Assumptions',(mi.assumptions||[]).join('; ')||'—'],
    ['Known limitations',(mi.limitations||[]).join('; ')||'—'],
    ['Source',mi.source||'—'],['Automated tests',mi.tests||'—']
  ])+'</details>';
  if(data.market_data_diagnostics)html+=marketDataDiagnostics(data.market_data_diagnostics);
  target.innerHTML=html;
  if(vt.svi?.length)drawVolatilityTrace(target,vt);
  if(data.market_data_diagnostics)drawMarketDataDiagnostics(target,data.market_data_diagnostics);
}

async function runIndependentValidation(){
  const output=$('diagnosticsOutput'),button=$('runIndependentValidation');
  button.disabled=true;button.textContent='Validating…';output.textContent='Running independent deterministic validation…';
  try{
    const response=await fetch('/api/validation/run',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({
        instrument:productDesk.current==='variance_swap'?'variance_swap':productDesk.current,
        fast_only:true,ticket:productPayload()
      })
    });
    const data=await response.json();
    if(!response.ok)throw Error(data.detail);
    renderIndependentValidation(data,output);
  }catch(error){
    output.innerHTML='<div class="error">'+escapeHtml(error.message)+'</div>';
  }finally{
    button.disabled=false;button.textContent='Run Independent Validation';
  }
}

function renderIndependentValidation(data,target){
  const rows=(data.results||[]).map(row=>[
    row.instrument,row.model,row.reference_methodology,
    numeric(row.production_result),numeric(row.reference_result),
    numeric(row.absolute_error),numeric(row.absolute_tolerance),
    '<span class="pnl-status '+(row.status||'').toLowerCase()+'">'+escapeHtml(row.status)+'</span>'
  ]);
  const stats=data.summary||{};
  target.innerHTML=riskMetrics([
    ['Independent checks',fmt(stats.total,0),'Fast deterministic fixture suite'],
    ['Passed',fmt(stats.passed,0),'Independent benchmark / identity'],
    ['Failed',fmt(stats.failed,0),'Tolerance breaches'],
    ['Unavailable',fmt((stats.unavailable||0)+(stats.not_applicable||0),0),'Not classified as pass']
  ])+riskTable('Independent Model Validation',[
    'Instrument','Model','Reference','Production','Reference value',
    'Abs error','Tolerance','Status'
  ],rows,'A ticket hashes the request; production pricing remains in Python. Internal consistency checks are not relabeled as independent benchmarks.')+
  '<small class="note">Validation runtime '+fmt(data.runtime_ms,2)+' ms · request '+escapeHtml(data.input_hash||'')+'</small>';
}

function marketDataDiagnostics(data){
  const curve=data.discount_curve||{},dividend=data.dividend_curve||{};
  return '<section><div class="row"><h2>Market Data & Curve Diagnostics</h2>'+
    '<small>'+escapeHtml(data.snapshot_id||'Snapshot unavailable')+' · '+escapeHtml(data.mode||'')+
    '</small></div>'+table('Treasury / Discount Curve',['Field','Value'],[
      ['Curve basis',data.curve_basis||'—'],
      ['Convention',curve.instrument_convention||'—'],
      ['Extrapolation policy',curve.extrapolation_policy||'—'],
      ['Maximum repricing error',data.max_curve_repric_error==null?'—':fmt(data.max_curve_repric_error,10)],
      ['SOFR anchor',data.sofr_anchor?escapeHtml(JSON.stringify(data.sofr_anchor)):'Unavailable / not requested']
    ])+'<div class="pnl-grid"><div id="marketZeroPlot" class="pnl-plot"></div><div id="marketForwardPlot" class="pnl-plot"></div></div>'+
    table('Original Treasury Quotes',['Tenor','Par yield'],Object.entries(curve.original_quotes||{}).map(([key,value])=>[
      key,percent(value,4)
    ]),'Observed quotes are retained separately from bootstrapped zero rates.')+
    table('Dividend Schedule',['Ex-date','Cash / share','Treatment'],(dividend.schedule||[]).map(row=>[
      row.ex_date,fmt(row.amount,4),row.kind
    ]),'Announced and projected dividends are labeled separately.')+
    table('Dividend / Forward Inputs',['Days','PV dividends','Equivalent yield','Forward'],(data.dividend_forward||[]).map(row=>[
      row.days,row.unavailable?'Unavailable':fmt(row.pv_dividends,4),
      row.unavailable?'Unavailable':percent(row.equivalent_yield,4),
      row.unavailable?'Unavailable':position(row.forward)
    ]),(dividend.warnings||[]).join(' ') )+
    ((data.warnings||[]).length?'<div class="warn-small">'+data.warnings.map(escapeHtml).join(' · ')+'</div>':'')+
    '</section>';
}

function drawMarketDataDiagnostics(target,data){
  const zero=target.querySelector('#marketZeroPlot'),forward=target.querySelector('#marketForwardPlot');
  if(typeof Plotly==='undefined')return;
  const rows=(data.discount_curve?.curve||[]).filter(row=>Number.isFinite(+row.days));
  if(zero&&rows.length)Plotly.react(zero,[{
    type:'scatter',mode:'lines+markers',name:'Zero rate',
    x:rows.map(x=>x.days),y:rows.map(x=>x.zero_rate),
    hovertemplate:'%{x:.0f} days<br>%{y:.4%}<extra></extra>'
  }],{...riskPlotLayout(false),title:'Bootstrapped zero-rate curve',xaxis:{title:'Days'}},riskPlotOptions());
  const forwards=(data.dividend_forward||[]).filter(row=>!row.unavailable);
  if(forward&&forwards.length)Plotly.react(forward,[{
    type:'scatter',mode:'lines+markers',name:'Equity forward',
    x:forwards.map(x=>x.days),y:forwards.map(x=>x.forward)
  }],{...riskPlotLayout(false),title:'Dividend-adjusted forward curve',xaxis:{title:'Days'}},riskPlotOptions());
}

function drawVolatilityTrace(target,trace){
  const plot=target.querySelector('#volTracePlot');
  if(!plot)return;
  const observed=(trace.observations||[]).map(row=>({
    x:row.log_moneyness,y:row.mid_iv,low:row.bid_iv,high:row.ask_iv
  })).filter(row=>Number.isFinite(row.x)&&Number.isFinite(row.y));
  const curves=(trace.svi||[]).flatMap(row=>(row.curve||[]).map(point=>({
    x:point.log_moneyness,y:point.iv
  })));
  const points=[...observed,...curves];
  if(!points.length){plot.textContent='No numeric volatility trace available.';return}
  const lo=Math.min(...points.map(p=>p.x)),hi=Math.max(...points.map(p=>p.x));
  const min=Math.min(...points.map(p=>p.y))*0.9,max=Math.max(...points.map(p=>p.y))*1.1;
  const W=plot.clientWidth||800,H=280,L=55,U=20,B=H-28;
  const X=x=>L+(W-L-18)*(x-lo)/(hi-lo||1),Y=y=>U+(B-U)*(max-y)/(max-min||1);
  let svg='<svg role="img" viewBox="0 0 '+W+' '+H+'">';
  for(const row of observed){
    if(Number.isFinite(row.low)&&Number.isFinite(row.high))
      svg+='<line x1="'+X(row.x)+'" y1="'+Y(row.low)+'" x2="'+X(row.x)+'" y2="'+Y(row.high)+'" stroke="#ffbd6d" stroke-width="2"/>';
    svg+='<circle cx="'+X(row.x)+'" cy="'+Y(row.y)+'" r="4" fill="#56e6c4"/>';
  }
  for(const row of trace.svi||[]){
    const curve=row.curve||[];
    if(curve.length)svg+='<path d="M'+curve.map(point=>X(point.log_moneyness)+','+Y(point.iv)).join(' L')+'" fill="none" stroke="#56e6c4" stroke-width="2.5"/>';
  }
  svg+='</svg>';plot.innerHTML=svg;
}

async function runProductComparison(){
  const button=$('runProductComparison');
  button.disabled=true;
  button.textContent='Running…';
  try{
    const response=await fetch('/api/equity/'+productDesk.current+'/compare',{
      method:'POST',headers:{'Content-Type':'application/json'},
      body:JSON.stringify({ticket:productPayload(),tolerance:.02})
    });
    const payload=await response.json();
    if(!response.ok)throw Error(payload.detail);
    if(!button.isConnected)return;
    $('compareRows').replaceChildren();
    const rows=payload.rows||[];
    if(rows.length){
      $('compareRows').insertAdjacentHTML('beforeend',table('Engine results',
        ['Engine','Price','Difference','SE','Runtime','Status'],
        rows.map(row=>[escapeHtml(row.name||row.engine||'Model'),row.price==null?'—':premium(row.price),
          row.difference==null?'—':premium(row.difference),
          row.standard_error==null?'—':fmt(row.standard_error,6),
          fmt(row.runtime_ms,2)+' ms',escapeHtml(row.status||'Review')])));
    }else{
      $('output').insertAdjacentHTML('beforeend','<div class="warn-small">No comparison is available for this product.</div>');
    }
  }catch(error){
    if(button.isConnected)$('output').insertAdjacentHTML('afterbegin','<div class="error">'+escapeHtml(error.message)+'</div>');
  }finally{
    button.disabled=false;
    button.textContent='Run Comparison';
  }
}

function formatGeneric(value){
  if(value===null||value===undefined)return '—';
  if(typeof value==='boolean')return value?'Yes':'No';
  if(Array.isArray(value)&&value.length&&value.every(Number.isFinite))return value.map(v=>fmt(v,6)).join(', ');
  if(Array.isArray(value))return value.length?escapeHtml(JSON.stringify(value)):'—';
  if(typeof value==='object')return escapeHtml(JSON.stringify(value));
  if(!Number.isFinite(+value))return escapeHtml(String(value));
  return Math.abs(+value)<1&&String(value).includes('.')?fmt(value,6):fmt(value,4);
}
function sourceValue(sources,key){
  if(!sources)return 'Unavailable';
  const values=Object.values(sources);
  if(sources[key]?.source)return sources[key].source;
  for(const item of values){if(item&&item[key]?.source)return item[key].source}
  return 'Backend';
}
function productKpis(r){
  const a=r.analytics||{},c=r.contract||{},t=productDesk.ticket;
  const items={
    american:[['Exercise premium',premium(r.early_exercise_premium),'Matched tree'],['Intrinsic',premium(r.intrinsic),'Immediate exercise'],['Time value',premium(r.time_value),'Above intrinsic']],
    digital:[['Trigger',stock(t.strike),t.option_type],['Payout',fmt(t.payout,2),t.payout_type==='cash'?'USD':'Shares'],['Spot',stock(r.inputs.spot),'Underlying']],
    asian:[['Strike',stock(t.strike),t.option_type],['Average',t.average,'Fixing method'],['Past fixings',String(t.past_fixings?.length||0),'Observed']],
    lookback:[['Strike',t.strike==null?'Floating':stock(t.strike),t.option_type],['Extreme',stock(t.historical_extreme),'Historical'],['Monitoring',t.monitoring,'Observation rule']],
    barrier:[['Barrier',stock(t.barrier),t.barrier_type?.replace('_',' / ')],['Prior hit',t.already_hit==null?'Unknown':t.already_hit?'Yes':'No','Reported history'],['Monitoring',t.monitoring,'Observation rule']],
    basket:[['Basket spot',stock(a.basket_spot),'Weighted level'],['Basket forward',stock(a.basket_forward),'At expiry'],['Assets',String(t.tickers?.length),'Underlyings']],
    variance:[['Fair volatility',percent(r.fair_vol),'Annualized'],['Strike volatility',percent(t.strike_vol),'Contract'],['Variance spread',fmt(r.variance_spread,6),'Decimal variance']],
    convertible:[['Bond floor',stock(a.bond_floor),'Debt value'],['Conversion value',stock(a.conversion_value),'Equity parity'],['Credit spread',fmt(t.spread*10000,1)+' bp','Over base rate']],
    autocallable:[['Loss probability',percent(a.loss_probability),'Principal loss'],['Fair coupon',percent(a.fair_coupon),'Per observation'],['Expected life',fmt(a.expected_life_years,2)+' yr','To redemption']]
  };
  return metrics([['Fair value',premium(r.price),escapeHtml(r.engine||r.model_selection?.engine||t.engine).replaceAll('_',' '),'green'],...items[t.instrument]]);
}
function productGreeks(r){
  const units={delta:'per $1 spot',gamma:'per $1²',theta:'per day',vega:'per vol point',rho:'per bp',cs01:'per credit bp'};
  const entries=Object.entries(r.greeks||{});
  if(!entries.length)return '';
  return metrics(entries.map(([k,v])=>[k.toUpperCase(),(Array.isArray(v)?v:[v]).map(x=>fmt(x,6)).join(' / '),units[k]||'']),'greeks deskGreek')+
    (r.contract?.tickers?.length>1?'<small>Asset order · '+escapeHtml(r.contract.tickers.join(' / '))+'</small>':'');
}
function payoffChart(r){
  if(r.price==null && productDesk.current!=='barrier')return '';
  const t=productDesk.ticket,k=t.instrument;
  const data={
    american:['Exercise value at expiry','Terminal spot ($)','Conditional on holding to expiry. Early exercise can change the realized cash flow.'],
    digital:['Digital payout','Terminal spot ($)','The strike itself pays zero.'],
    asian:['Average-price payoff','Final average ($)','The full fixing schedule determines the final average.'],
    basket:['Basket payoff','Final basket level ($)','The horizontal axis is the weighted basket level.'],
    variance:['Variance settlement','Realized volatility (%)','Annualized realized variance less strike variance, scaled by the variance notional.'],
    convertible:['Redemption or conversion','Terminal spot ($)','At maturity, the holder receives the higher of face and conversion value, plus the final coupon.'],
    autocallable:['Principal at maturity','Worst final performance (%)','For surviving notes. Coupons are separate. A previous breach can change the redemption amount.'],
    barrier:['Barrier payoff','Terminal spot ($)','The path determines whether the option is active. The chart shows the active and inactive outcomes.'],
    lookback:t.strike==null?['Floating-strike payoff','Terminal spot ($)','Assumes the supplied extreme holds until the final observation.']:['Fixed-strike payoff','Final running '+(t.option_type==='call'?'high':'low')+' ($)','Payoff depends on the running extreme over the contract.']
  }[k];
  return '<section class="night"><h2>'+data[0]+'</h2><div id="payoff69" class="plot"></div><small>'+data[1]+' · '+data[2]+' Gross long payoff before premium.</small></section>';
}
function drawPayoff(r){
  const el=$('payoff69');if(!el)return;
  const t=productDesk.ticket,k=t.instrument,call=t.option_type==='call',sign=call?1:-1;
  const strike=t.strike??t.historical_extreme??1,vanilla=x=>Math.max(sign*(x-strike),0);
  let lo=0,hi=Math.max(strike*1.65,(r.inputs.spot||0)*1.4,1),curves=[['Expiry payoff',vanilla]],knots=[strike];
  if(k==='digital'){
    const payout=x=>t.payout*(t.payout_type==='asset'?x:1);
    curves=[['Payout',x=>sign*(x-strike)>0?payout(x):0]];
    knots.push(strike*(call?1.000000001:.999999999));
  }
  if(k==='variance'){
    hi=Math.max(60,t.strike_vol*170);knots=[t.strike_vol*100];
    curves=[['Settlement',x=>t.notional*10000*((x/100)**2-t.strike_vol**2)]];
  }
  if(k==='convertible'){
    hi=Math.max(1,1.6*r.inputs.spot,t.conversion_ratio?1.5*t.face/t.conversion_ratio:0);
    knots=t.conversion_ratio?[t.face/t.conversion_ratio]:[];
    curves=[['Redemption',x=>Math.max(t.face,x*t.conversion_ratio)+t.face*t.coupon_rate/t.frequency]];
  }
  if(k==='autocallable'){
    hi=150;knots=[100,t.knock_in*100,t.knock_in*100+1e-7];
    const loss=x=>t.notional*Math.min(x/100,1);
    curves=[['No prior breach',x=>x<=100*t.knock_in?loss(x):t.notional]];
    if(t.monitoring!=='maturity'){
      if(t.already_hit)curves=[];
      curves.push(['Prior breach',loss]);
    }
  }
  if(k==='lookback'&&t.strike!=null){
    if(call)lo=t.historical_extreme;else hi=t.historical_extreme;
    hi=Math.max(lo*1.4,hi);
  }
  if(k==='barrier'){
    const knockIn=t.barrier_type.endsWith('in'),down=t.barrier_type.startsWith('down');
    hi=Math.max(hi,t.barrier*1.4);knots.push(t.barrier);
    curves=[['Barrier touched',x=>knockIn?vanilla(x):0]];
    if(!t.already_hit)curves.push(['Never touched',x=>(down?x<=t.barrier:x>=t.barrier)?null:knockIn?0:vanilla(x)]);
  }
  const x=[...new Set([...Array.from({length:201},(_,i)=>lo+(hi-lo)*i/200),...knots.filter(n=>n>=lo&&n<=hi)])].sort((a,b)=>a-b);
  const layout=riskPlotLayout();
  layout.yaxis.tickprefix='$';layout.legend={orientation:'h',y:1.16};
  if(curves.length>1)layout.margin.t=55;
  Plotly.react(el,curves.map(([name,fn],i)=>({name,x,y:x.map(fn),mode:'lines',line:{color:i?'#ffc372':'#59e0c1',width:2.6,dash:i?'dash':'solid'},hovertemplate:'%{x:.3f} · $%{y:.4f}<extra>'+name+'</extra>'})),layout,riskPlotOptions());
}
function productAnalytics(r){
  const productSections=[
    ['Result fields',r.result||{}],['Lifecycle',r.lifecycle||{}],
    ['Correlation',r.correlation||{}]
  ];
  return productSections.filter(([,values])=>Object.keys(values).length)
    .map(([title,values])=>table(title,['Field','Value'],Object.entries(values).map(([key,value])=>[key.replaceAll('_',' '),formatGeneric(value)]))).join('');
}
function productComparison(r){
  return '<section><div class="row"><div><h2>Model Comparison</h2><small>Engine cross-check only · No independent market quote supplied.</small></div>'+
    '<button class="secondary" id="runProductComparison">Run Comparison</button></div><div id="compareRows"></div></section>';
}
function genericChart(r){
  if(r.contract?.observation_days && r.analytics?.call_probabilities){
    const a=r.analytics;
    return '<section class="night"><h2>Redemption probability by observation</h2>'+
      '<div id="genericPlot" class="plot"></div>'+
      '<small>Unconditional Monte Carlo probabilities. The final bar includes every path reaching maturity.</small></section>'+
      metrics([['Coupon PV',premium(a.coupon_pv),'Per note'],['Principal PV',premium(a.principal_pv),'Per note'],
        ['Fair coupon',a.fair_coupon==null?'—':percent(a.fair_coupon,2),'Per observation'],
        ['Expected life',fmt(a.expected_life_years,2)+' years','Time to redemption']]);
  }
  return '';
}
function drawGenericChart(){
  const plot=$('genericPlot');if(!plot)return;
  const r=productDesk.result;
  if(r.contract?.observation_days && r.analytics?.call_probabilities){
    const days=r.contract.observation_days;
    const y=[...r.analytics.call_probabilities,r.analytics.maturity_probability];
    if(typeof Plotly==='undefined'){
      plot.textContent=days.map((d,i)=>d+'d '+percent(y[i],2)).join(' · ');return;
    }
    Plotly.react(plot,[{type:'bar',x:days.map((d,i)=>d+'d · '+(i===days.length-1?'Maturity':'Call')),
      y,text:y.map(v=>percent(v,2)),textposition:'outside',cliponaxis:false,
      marker:{color:y.map((_,i)=>i===days.length-1?'#76b7e8':'#44d6b1')},
      hovertemplate:'%{x}<br>%{y:.2%}<extra></extra>'}],
      {...riskPlotLayout(),height:310,yaxis:{tickformat:'.0%',range:[0,1.2*Math.max(...y)],gridcolor:'#294258'}},riskPlotOptions());
    return;
  }
}

function markCheck(r){
  if(!Number.isFinite(r.price))return '';
  return '<section class="markCheck"><label>Independent mark ($)<input aria-label="Independent mark" placeholder="Optional" type="number" step="any"></label>'+
    '<div><small>Model − mark</small><h2 id="markGap">—</h2></div><small>Use a same-date quote for identical terms, currency and pricing units. An engine comparison checks model consistency.</small></section>';
}
function bindMark(r){
  const input=document.querySelector('.markCheck input');
  if(input)input.oninput=()=>{$('markGap').textContent=Number.isFinite(input.valueAsNumber)?premium(r.price-input.valueAsNumber):'—'};
}
