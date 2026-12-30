let validationExpiry='all',validationData=null;
async function loadValidation(){
  const button=$('moreQuotes'),status=$('validationStatus');
  button.disabled=true;
  status.textContent='Pricing withheld '+symbol+' options…';
  try{
    const resp=await fetch('/market-validation/'+encodeURIComponent(symbol));
    const v=await resp.json();
    if(!button.isConnected)return;
    if(!resp.ok)throw Error();
    validationData=v;
    validationExpiry='all';
    status.textContent=v.symbol+' · '+v.asof+' · American exercise · USD per share';
    renderValidation();
  }catch{status.textContent='Could not load held-out strikes. Retry the comparison.'}
  finally{button.disabled=false}
}
function validationRows(){
  return validationData.rows.filter(r=>validationExpiry==='all'||r.expiry===validationExpiry);
}
function signedPremium(x){
  if(!hasNumber(x))return '—';
  return (+x>0?'+':'')+premium(x);
}
function signedPercent(x){
  return hasNumber(x)?(+x>0?'+':'')+percent(x):'—';
}
function renderValidation(){
  const v=validationData,c=v.counts,s=v.summary;
  const controls=$('batchControls'), results=$('batchResults');
  if($('batchPlot'))Plotly.purge('batchPlot');
  const dates=[...new Set(v.rows.map(r=>r.expiry))];
  controls.innerHTML='<section class="inputs"><label>Expiry<select id="validationExpiry">'+
    '<option value="all">All expiries</option>'+dates.map(d=>
      '<option value="'+escapeHtml(d)+'" '+(validationExpiry===d?'selected':'')+'>'+escapeHtml(d)+'</option>').join('')+
    '</select></label><button id="validationCsv">Export comparison CSV</button>'+
    '<small>FoMo American CRR tree · '+v.tree_steps+' steps · withheld-strike validation</small></section>';
  $('validationExpiry').onchange=()=>{validationExpiry=$('validationExpiry').value;renderValidation()};
  $('validationCsv').onclick=exportValidation;
  const warning=v.refresh_failed||v.stale;
  const notice=warning?'<section class="error">'+
    (v.refresh_failed?'Refresh failed. This is the last validated snapshot. ':'')+
    (v.stale?'Snapshot is more than four calendar days old. ':'')+
    'Check the date before relying on these comparisons.</section>':'';
  results.innerHTML=notice+metrics([
    ['Compared',c.compared+' / '+c.withheld,c.training_inverted+' calibration quotes · all expiries'],
    ['Within bid/ask',s.inside_fraction==null?'—':percent(s.inside_fraction,1),s.inside_spread+' of '+c.compared+' compared · all expiries',''],
    ['Mean absolute error',premium(s.mae),'USD per share'],
    ['RMSE',premium(s.rmse),'USD per share']
  ]);
  const rows=validationRows();
  const priced=rows.filter(r=>hasNumber(r.model_price));
  const unknown=rows.length-priced.length;
  if(v.rows.length){
    results.innerHTML+='<section><div class="row"><div><h2>Quote coverage</h2>'+
      '<small class="note">The target strike and all of its option sides are excluded from calibration. '+
      'Training IVs are solved from American option prices and interpolated using the nearest usable strikes.</small></div>'+
      '<div class="kpi-stack"><div><small>Published</small><b>'+c.quoted+'</b></div>'+
      '<div><small>Training quotes</small><b>'+c.training+'</b></div>'+
      '<div><small>Held out</small><b>'+c.withheld+'</b></div></div></div></section>';
  }
  if(priced.length){
    results.innerHTML+=chartBox('Model price vs market midpoint',
      'Each dot is a withheld option. Horizontal whiskers show bid and ask. The diagonal indicates exact agreement.').replace('id="plot"','id="batchPlot"');
  }else{
    results.innerHTML+='<section><h2>No comparable held-out strikes</h2><p class="note">Additional usable quotes are required to bracket a target strike. No synthetic price is shown.</p></section>';
  }
  const cellStatus=r=>r.inside_spread===null?'<span class="vc-status unavailable">Unavailable</span>':
    '<span class="vc-status '+(r.inside_spread?'pass':'review')+'">'+escapeHtml(r.status)+'</span>';
  results.innerHTML+=table('Withheld market quotes · '+(validationExpiry==='all'?'all expiries':escapeHtml(validationExpiry)),
    ['Expiry','Side','Strike','Bid','Ask','Mid','FoMo American','Difference','Error %','Model IV','Bracket strikes','European ref.','Status'],
    rows.map(r=>[escapeHtml(r.expiry),escapeHtml(r.side),usd(r.strike),premium(r.bid),
      premium(r.ask),premium(r.market_mid),premium(r.model_price),signedPremium(r.difference),
      signedPercent(r.relative_difference),percent(r.model_iv),hasNumber(r.training_left)&&hasNumber(r.training_right)?
        usd(r.training_left)+' – '+usd(r.training_right):'—',premium(r.european_reference),
      cellStatus(r)+(r.reason?'<small>'+escapeHtml(r.reason)+'</small>':'')]),
    priced.length+' compared · '+unknown+' unavailable in view. Difference = model − midpoint. European reference uses the same training IV; the traded contracts are American-style.',
    'compare-table');
  results.innerHTML+='<section><h2>Method and evidence</h2><ul>'+
    [...v.limitations,...v.warnings].map(x=>'<li>'+escapeHtml(x)+'</li>').join('')+
    '</ul><small>Source: '+escapeHtml(v.source)+' · Treasury curve '+escapeHtml(v.curve_date)+
    ' · <a href="https://raw.githubusercontent.com/vamshikrishna598/FoMo/market-data/snapshot.json">Latest published snapshot</a></small></section>';
  if(priced.length){
    const max=Math.max(...priced.flatMap(r=>[r.ask,r.model_price]))*1.08;
    const scatter=(subset,name,color)=>({type:'scatter',mode:'markers',name,
      x:subset.map(r=>r.market_mid),y:subset.map(r=>r.model_price),
      text:subset.map(r=>r.expiry+' · '+r.side+' · strike '+usd(r.strike)),
      error_x:{type:'data',symmetric:false,array:subset.map(r=>r.ask-r.market_mid),
        arrayminus:subset.map(r=>r.market_mid-r.bid),visible:true,color},
      marker:{color,size:8},hovertemplate:'%{text}<br>Market %{x:.4f}<br>FoMo %{y:.4f}<extra></extra>'});
    plot([{type:'scatter',mode:'lines',name:'Exact agreement',x:[0,max],y:[0,max],
      line:{color:'#9cb2c5',dash:'dash',width:1}},
      scatter(priced.filter(r=>r.inside_spread),'Within bid/ask','#58e2bf'),
      scatter(priced.filter(r=>!r.inside_spread),'Outside bid/ask','#ffbd7a')],
      'Market midpoint (USD per share)','FoMo price (USD per share)',{},'batchPlot');
  }
}

function exportValidation(){
  const v=validationData;
  const fields=['symbol','asof','curve_date','spot','rate','dividend_yield','expiry','days','side','strike','bid','ask','market_mid',
    'model_iv','model_price','european_reference','difference','relative_difference',
    'training_left','training_right','training_left_iv','training_right_iv','status','reason','tree_steps','source','quote_type','currency','unit','refresh_failed','stale'];
  const quote=x=>'"'+String(x??'').replaceAll('"','""')+'"';
  const csv=[fields.join(','),...validationRows().map(row=>fields.map(k=>
    quote(({...v,...row})[k])).join(','))].join('\n');
  const url=URL.createObjectURL(new Blob([csv],{type:'text/csv;charset=utf-8;'}));
  const a=document.createElement('a');
  a.href=url;a.download='FoMo-'+v.symbol+'-'+v.asof+'-market-validation.csv';
  a.click();
  setTimeout(()=>URL.revokeObjectURL(url),1000);
}

