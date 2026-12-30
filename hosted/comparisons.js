function displayCheck(key, c=comparisons[key]){
  const target=$('comparison'), live=typeof startDesk==='function';
  const value=x=>x==null?'—':Number(x).toFixed(Math.abs(x)<1?5:3);
  const gap=c.skip||c.market==null||c.price==null?null:c.price-c.market;
  const pct=gap==null?null:100*gap/c.market;
  const prefix=gap>0?'+':'';
  const spread=c.bid!=null;
  const inside=spread&&c.price>=c.bid&&c.price<=c.ask;
  const status=c.basis==='model'?'Model only':c.basis==='proxy'?'Proxy only':gap==null?'Gap withheld':spread?(inside?'Inside spread':c.price<c.bid?'Below bid':'Above ask'):key==='variance'?'Listed benchmark':'Single price';
  const fields=[[c.label,value(c.market)],['FoMo reference',value(c.price)],['Absolute gap',gap==null?'—':value(Math.abs(gap))],['Model − market (%)',pct==null?'—':prefix+pct.toFixed(2)+'%']];
  const detail=spread?'Bid '+value(c.bid)+'  /  Ask '+value(c.ask)+'  ·  ':'';
  target.innerHTML='<section class="check"><div class="checkhead"><div><div class="eyebrow">Market comparison · '+(c.basis?'Daily · ':'Archive · ')+c.date+(c.date.endsWith('Dec')?' 2026':'')+'</div><h2>'+c.name+'</h2><small>'+c.code+' · '+c.unit+'</small></div><span class="badge '+(inside?'pass':gap==null||spread||Math.abs(pct)>1?'review':'')+'">'+status+'</span></div>'+
    '<div class="figures">'+fields.map(([k,v])=>'<div><small>'+k+'</small><strong>'+v+'</strong></div>').join('')+'</div>'+
    '<small>'+detail+(live?'Independent reference contract. Editing the ticket above does not change its terms.':'Dated reference contract · fixed inputs')+'</small>'+
    (c.model_iv==null?'':'<p><b>Calibration IV '+(100*c.model_iv).toFixed(2)+'%</b> · Market-implied IV '+(100*c.diagnostic_iv).toFixed(2)+'% (diagnostic only)</p>')+
    '<p>'+c.note+'</p><details><summary>Pricing inputs and sensitivity</summary><ul>'+c.inputs.map(x=>'<li>'+x+'</li>').join('')+'</ul>'+
    Object.entries(c.scenarios).map(([k,v])=>'<small>'+k+' · '+value(v)+'</small>').join('')+'</details>'+
    '<div class="footlinks">'+Object.entries(c.sources).map(([k,v])=>'<a target="_blank" rel="noopener noreferrer" href="'+v+'">'+k+' ↗</a>').join('')+'</div><div class="extras"></div></section>';
  if(c.basis==='proxy'&&spread)target.querySelector('.check small').append(inside?' · Within proxy spread':' · Outside proxy spread');
  if(!live)return;
  const extra=target.querySelector('.extras');
  if(key==='american'){
    extra.innerHTML='<details><summary>Test additional American options on the selected stock</summary><button id="moreQuotes">Load withheld strikes</button><p id="validationStatus" role="status"></p><div id="batchControls"></div><div id="batchResults"></div></details>';
    $('moreQuotes').onclick=loadValidation;
  }
  if(!c.basis&&key==='digital'){
    extra.innerHTML='<button>Check Kalshi · Dec 28 close</button> <small role="status"></small>';
    extra.querySelector('button').onclick=async function(){
      this.disabled=true;
      const output=extra.querySelector('small');output.textContent='Checking the minute ending at 16:00 ET…';
      try{
        const q=await (await fetch('/api/session/binary')).json();
        if(q.ticker!==c.code||q.end!==1798491600||!(q.bid>0&&q.bid<=q.ask&&q.ask<1)||!q.source.startsWith('https://external-api-read.kalshi.com/'))throw Error();
        if(!extra.isConnected)return;
        displayCheck(key,{...c,bid:q.bid,ask:q.ask,market:(q.bid+q.ask)/2,date:'28 Dec',label:'Minute midpoint',skip:false,
          note:'Dec 28 closing-minute benchmark. Exact synchronization with the SPX closing quotes is unconfirmed.',
          inputs:c.inputs.slice(1),sources:{...c.sources,'Minute data':q.source}});
      }catch{output.textContent='No matching historical minute verified. Gap withheld.';this.disabled=false}
    };
  }
  if(!c.basis&&key==='variance'){
    extra.innerHTML='<details><summary>Reprice with an independent SPX option strip</summary><p>Use Dec 29 closing European quotes for Jan 15, 2027 PM. Enter strike, side, bid, ask in CSV format, one row per strike without a header. Include at least five out-of-the-money strikes per wing. Thin wings can understate variance.</p><form><div class="inputs"><label>Forward<input type="number" name="fwd" min="1" step="any" required></label><label>Continuous rate (%)<input name="rate" type="number" min="-5" max="25" step="any" required></label></div><textarea name="strip" aria-label="European option quotes" required placeholder="strike,put or call,bid,ask"></textarea><label><input type="checkbox" required> I verified the date, expiry, source and settlement convention.</label><p><button>Calculate strip benchmark</button></p></form><p role="status"></p></details>';
    const out=extra.querySelector('[role=status]');
    extra.querySelector('form').oninput=()=>out.textContent='';
    extra.querySelector('form').onsubmit=async function(e){
      e.preventDefault();const f=this.elements, raw=f.strip.value;
      const rows=raw.trim().split(/\r?\n/).map(l=>l.split(',').map(x=>x.trim().toLowerCase()));
      const data=()=>JSON.stringify({forward:+f.fwd.value,rate:+f.rate.value/100,rows});
      const body=data();out.textContent='Calculating…';
      try{
        const res=await fetch('/api/session/strip',{method:'POST',headers:{'Content-Type':'application/json'},body});
        const x=await res.json();
        if(!res.ok)throw Error(typeof x.detail==='string'?x.detail:'Check the quote rows and sides.');
        if(body!==data()||raw!==f.strip.value)return;
        out.textContent='User strip · '+rows.length+' strikes · '+x.inputs[2]+' · FoMo '+value(x.price)+' vs '+value(x.market)+' · gap '+(100*(x.price/x.market-1)).toFixed(2)+'%. '+x.note;
      }catch(err){out.textContent=err.message}
    };
  }
}


function showSession(key,rows,day,failed){
 const target=$('comparison');
 const raw=rows?.[key];
 const usable=raw&&raw.date===day&&raw.kind===key;
 function show(archive){
   if(archive)displayCheck(key);
   else if(usable){
     const esc=x=>{const node=document.createElement('span');node.textContent=String(x);return node.innerHTML.replaceAll('"','&quot;')};
     const c={...raw,scenarios:{},sources:{},inputs:raw.inputs.map(esc)};
     for(const field of ['date','name','unit','code','note','label'])c[field]=esc(raw[field]);
     for(const [name,url] of Object.entries(raw.sources)){
       if(typeof url==='string'&&url.startsWith('https://'))c.sources[esc(name)]=esc(url);
     }
     displayCheck(key,c);
   }else target.innerHTML='<section class="check"><h2>Market comparison</h2><p>No comparison was published for this snapshot. No previous price has been substituted.</p></section>';
   const tools=document.createElement('div');tools.className='session-tools';
   const label=document.createElement('small');
   const old=Date.now()-Date.parse(day+'T23:59:59Z')>4*86400000;
   label.textContent=archive?'Historical example · separate contract and date':(failed?'Refresh unavailable · ':'')+(old?'Stale snapshot · ':'')+'Snapshot '+(day||'unavailable')+' · end of day';
   if(old||failed)label.style.color='#935414';
   const btn=document.createElement('button');btn.textContent=archive?'Return to daily comparison':'Inspect historical example';
   btn.onclick=()=>show(!archive);
   tools.append(label,btn);
   target.querySelector('.check').append(tools);
 }
 show(false);
}
