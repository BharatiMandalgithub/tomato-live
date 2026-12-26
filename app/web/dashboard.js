'use strict';
// All requests are same-origin. JWTs are kept only in this page's memory.
// The fixed payment key is the assignment's PUBLIC mock-provider key, never a real secret.
const MOCK_WEBHOOK_KEY = 'whsec_aiopen_r2_test';
const $ = (id) => document.getElementById(id);
const terminal = (order) => ['DELIVERED', 'CANCELLED'].includes(order?.status);
const label = (s) => s ? s.toLowerCase().replaceAll('_', ' ').replace(/^./, c => c.toUpperCase()) : '—';
const short = (s) => s ? s.slice(0, 8) + '…' : '—';
const coords = (loc) => loc ? `${loc.lat.toFixed(5)}, ${loc.lng.toFixed(5)}` : '—';
const state = { actors: null, order: null, payload: null, key: null, event: null, offer: null, busy: false,
  stream: null, streamLabel: 'Idle', generation: 0, timer: null, polling: false, pollPromise: null, lastPing: 0, movement: 0, riderPosition: null };
let feedbackTimer;
function log(message, error = false) {
  const list = $('activity-log'); list.querySelector('.log-empty')?.remove();
  const li = document.createElement('li'); const when = document.createElement('time');
  when.textContent = new Date().toLocaleTimeString([], {hour:'2-digit', minute:'2-digit', second:'2-digit'});
  const content = document.createElement('span'); content.textContent = message;
  li.append(when,content); if(error) li.className = 'log-error'; list.prepend(li);
  while(list.children.length > 30) list.lastElementChild.remove();
}
function notify(message, error = false) {
  const el = $('feedback'); el.textContent = message; el.className = `feedback${error ? ' error' : ''}`; el.hidden = false;
  clearTimeout(feedbackTimer); feedbackTimer = setTimeout(() => {el.hidden = true;}, 6500); log(message,error);
}
function auth(actor) { return { Authorization: `Bearer ${actor.token}` }; }
async function api(path, {method='GET', actor, data, headers={}, raw}={}) {
  const controller = new AbortController(); const timeout = setTimeout(() => controller.abort(), 90000);
  try {
    const response = await fetch(path,{method,headers:{...(actor ? auth(actor) : {}), ...(data !== undefined || raw !== undefined ? {'Content-Type':'application/json'} : {}),...headers},body: raw ?? (data === undefined ? undefined : JSON.stringify(data)),signal:controller.signal,cache:'no-store'});
    const json = await response.json().catch(() => null);
    if (!response.ok) { const error = new Error(`${response.status}: ${json?.error?.message || response.statusText || 'Request failed'}`); error.status = response.status; throw error; }
    if(!json) throw new Error('Server returned an unexpected response.');
    return json;
  } catch (error) {
    if(error.name === 'AbortError') throw new Error('Request timed out. Retry; the service may be waking up.');
    throw error;
  } finally { clearTimeout(timeout); }
}
function orderPath(suffix='') { return `/api/orders/${encodeURIComponent(state.order.id)}${suffix}`; }
function riderPath(suffix='') { return `/api/riders/${encodeURIComponent(state.actors.rider.id)}${suffix}`; }
function render() {
  const o = state.order, a = state.actors, s = o?.status, paid = o?.payment_status === 'PAID';
  const myRider = Boolean(a && o?.rider_id === a.rider.id);
  $('stat-status').textContent = o ? label(s) : 'Not started';
  $('stat-id').textContent = o ? `Order ${short(o.id)}` : 'No current order'; $('stat-id').title = o?.id || '';
  $('stat-payment').textContent = o ? label(o.payment_status) : '—';
  $('stat-total').textContent = o ? `₹${Number(o.total).toLocaleString('en-IN',{maximumFractionDigits:2,minimumFractionDigits:2})}` : 'Order total';
  $('stat-rider').textContent = o?.rider_id ? 'Assigned' : o ? 'Unassigned' : '—';
  $('stat-online').textContent = o?.rider_id ? terminal(o) ? 'Delivery closed' : o.rider_online === true ? 'Rider online' : o.rider_online === false ? 'Location stale' : 'Awaiting live location' : 'No rider assigned';
  $('stat-eta').textContent = o?.eta_minutes != null ? `${o.eta_minutes} min` : '—';
  $('setup').disabled = !!a || state.busy;
  $('create').disabled = !a || !!o || state.busy;
  $('total').disabled = !!state.payload || state.busy;
  $('key').value = state.key || '';
  $('pay').disabled = !o || paid || terminal(o) || state.busy || s !== 'PLACED';
  $('replay').disabled = !o || !state.payload || state.busy;
  $('cancel').disabled = !o || !['PLACED','PAYMENT_PENDING','ACCEPTED','READY'].includes(s) || state.busy;
  $('accept-food').disabled = !o || s !== 'PLACED' || !paid || state.busy;
  $('ready').disabled = s !== 'ACCEPTED' || state.busy;
  $('accept-offer').disabled = !state.offer || s !== 'READY' || !!o?.rider_id || state.busy;
  $('pickup').disabled = !myRider || s !== 'READY' || state.busy;
  $('move').disabled = !myRider || s !== 'PICKED_UP' || state.busy;
  $('deliver').disabled = !myRider || s !== 'PICKED_UP' || state.busy;
  $('reset').disabled = !a || (!!o && !terminal(o)) || state.busy;
  $('reconnect').disabled = !o || terminal(o) || state.busy;
  $('ask').disabled = !o || state.busy; $('question').disabled = !o || state.busy;
  $('offer-state').textContent = o?.rider_id ? myRider ? 'Offer accepted' : 'Assigned to another rider' : state.offer ? 'New offer available' : s === 'READY' ? 'Waiting for dispatch…' : 'No pending offer';
  $('offer-note').textContent = o?.rider_id ? myRider ? `Rider ${short(o.rider_id)}` : 'Other test riders may be online. Cancel this order if needed.' : state.offer ? `Offer ${short(state.offer.offer_id)} · expires in 30 s from creation` : s === 'READY' ? 'The worker is searching for a nearby free rider.' : 'Offers appear after the order is ready.';
  $('actors').hidden = !a;
  if(a) $('actors').textContent = `Customer ${short(a.customer.id)} · Restaurant ${short(a.restaurant.id)} · Rider ${short(a.rider.id)} (capacity ${a.rider.capacity})`;
  for (const [i, done, active] of [[1,!!a,!a],[2,!!o && paid,!!a && (!o || !paid)],[3,!!o && ['READY','PICKED_UP','DELIVERED'].includes(s),!!o && paid && ['PLACED','ACCEPTED'].includes(s)],[4,s==='DELIVERED',s==='READY'||s==='PICKED_UP']]) {
    const el = $(`step-${i}`); el.className = `step-number${done?' done':active?' active':''}`; el.textContent=done?'✓':String(i);
  }
  const progress = !o ? -1 : s==='PLACED' ? 0 : s==='ACCEPTED' ? 1 : s==='READY' ? (o.rider_id ? 3 : 2) : s==='PICKED_UP' ? 4 : s==='DELIVERED' ? 5 : -1;
  [...$('timeline').children].forEach((el,i)=>el.classList.toggle('complete',i<=progress));
  $('stream-state').textContent=state.streamLabel; $('stream-state').className=`status-pill${state.streamLabel==='Live' || state.streamLabel==='Complete'?' live':state.streamLabel==='Disconnected'?' error':''}`;
  $('pickup-coords').textContent=coords(o?.pickup); $('dropoff-coords').textContent=coords(o?.dropoff);
  $('rider-coords').textContent=coords(o?.rider_location); $('location-time').textContent=o?.rider_location?.last_seen ? new Date(o.rider_location.last_seen).toLocaleTimeString() : '—';
  drawPlot(o);
}
function drawPlot(o) {
  const visible=!!(o?.pickup && o?.dropoff); $('plot').hidden=!visible; $('map-empty').hidden=visible;
  if(!visible) return;
  const rider=o.rider_location, points=[o.pickup,o.dropoff,...(rider?[rider]:[])];
  const xs=points.map(p=>p.lng), ys=points.map(p=>p.lat); const minX=Math.min(...xs), maxX=Math.max(...xs), minY=Math.min(...ys), maxY=Math.max(...ys);
  const pos=p=>[maxX===minX?50:17+(p.lng-minX)/(maxX-minX)*62, maxY===minY?45:72-(p.lat-minY)/(maxY-minY)*50];
  const place=(id,p)=>{const el=$(id);el.hidden=!p;if(p){const [x,y]=pos(p);el.style.left=`${x}%`;el.style.top=`${y}%`;}};
  place('pickup-point',o.pickup); place('dropoff-point',o.dropoff); place('rider-point',rider);
  const map=$('coordinate-view'), [x1,y1]=pos(o.pickup), [x2,y2]=pos(o.dropoff), dx=(x2-x1)*map.clientWidth/100, dy=(y2-y1)*map.clientHeight/100;
  const line=$('plot-line');line.style.left=`${x1}%`;line.style.top=`${y1}%`;line.style.width=`${Math.hypot(dx,dy)}px`;line.style.transform=`rotate(${Math.atan2(dy,dx)}rad)`;
  map.setAttribute('aria-label',`Schematic coordinate plot: pickup ${coords(o.pickup)}, drop-off ${coords(o.dropoff)}, rider ${coords(rider)}. Not a road map.`);
}
function applySnapshot(snapshot) {
  if(!state.order || snapshot.id !== state.order.id) return;
  const previous = state.order, changed = previous.status !== snapshot.status || previous.rider_id !== snapshot.rider_id || previous.payment_status !== snapshot.payment_status;
  state.order = {...previous,...snapshot};
  if(changed) log(`Order ${label(state.order.status)}${state.order.rider_id && !previous.rider_id ? ' · rider assigned' : ''}${previous.payment_status!==snapshot.payment_status ? ` · payment ${label(snapshot.payment_status)}`:''}`);
  if(state.order.rider_id || terminal(state.order)) state.offer=null;
  if(terminal(state.order)) { stopPolling(); state.streamLabel='Complete'; }
  render();
}
async function refresh() { const id=state.order?.id; if(!id) return; const result=await api(orderPath(),{actor:state.actors.customer}); if(state.order?.id===id) applySnapshot(result); }
function stopStream() { state.stream?.abort(); state.stream=null; }
function stopPolling() { clearInterval(state.timer); state.timer=null; }
async function track() {
  stopStream(); if(!state.order || terminal(state.order)) return;
  const controller=new AbortController(); state.stream=controller;const id=state.order.id;
  state.streamLabel='Connecting';render();
  try {
    const response=await fetch(orderPath('/track'),{headers:{...auth(state.actors.customer),Accept:'text/event-stream'},signal:controller.signal,cache:'no-store'});
    if(!response.ok) throw new Error(`Tracking returned HTTP ${response.status}`);
    if(!response.body || !response.headers.get('content-type')?.includes('text/event-stream')) throw new Error('Server did not return a tracking stream.');
    if(state.stream!==controller)return;
    state.streamLabel='Live';render();
    const reader=response.body.getReader(),decoder=new TextDecoder();let buffer='';
    try {
      while(!controller.signal.aborted){const {done,value}=await reader.read();if(done)break;buffer+=decoder.decode(value,{stream:true});
        // The SSE delimiter can be divided across network chunks.
        let match; while((match=/\r?\n\r?\n/.exec(buffer))){const frame=buffer.slice(0,match.index);buffer=buffer.slice(match.index+match[0].length);const data=frame.split(/\r?\n/).filter(line=>line.startsWith('data:')).map(line=>line.slice(5).trimStart()).join('\n');
          if(data && state.stream===controller && state.order?.id===id) {applySnapshot(JSON.parse(data));}
        }
      }
    }finally{reader.releaseLock();}
    if(state.stream===controller){state.streamLabel=terminal(state.order)?'Complete':'Disconnected';render();}
  }catch(error){if(!controller.signal.aborted && state.stream===controller){state.streamLabel='Disconnected';log(error.message,true);render();}}
  finally{if(state.stream===controller)state.stream=null;}
}
async function ping() {
  await api(riderPath('/location'),{method:'POST',actor:state.actors.rider,data:state.riderPosition});state.lastPing=Date.now();
}
async function poll() {
  if(state.polling || state.busy || !state.order || terminal(state.order)) return;
  const id=state.order.id;state.polling=true;
  try{
    if(Date.now()-state.lastPing>=5000 && (!state.order.rider_id || state.order.rider_id===state.actors.rider.id))await ping();
    if(state.order.status==='READY' && !state.order.rider_id){const result=await api(riderPath('/offers'),{actor:state.actors.rider});if(state.order?.id===id && state.order.status==='READY' && !state.order.rider_id){const next=result.offers.find(x=>x.order_id===id)||null;if(next && state.offer?.offer_id!==next.offer_id)log('Dispatch worker created a rider offer.');state.offer=next;render();}}
    if(state.streamLabel!=='Live')await refresh();
  }catch(error){if(state.order?.id===id){state.offer=null;log(`Background update: ${error.message}`,true);render();}}
  finally{state.polling=false;}
}
function startPolling(){stopPolling();state.timer=setInterval(()=>{if(!state.pollPromise){state.pollPromise=poll().finally(()=>{state.pollPromise=null;});}},1000);}
function run(fn){return async(event)=>{event?.preventDefault();if(state.busy)return;state.busy=true;render();try{if(state.pollPromise)await state.pollPromise;await fn();}catch(error){notify(error.message || 'Request failed',true);}finally{state.busy=false;render();}};}
$('setup').addEventListener('click',run(async()=>{
  // Use a slightly varied synthetic point, not the viewer's location.
  if(!crypto.randomUUID || !crypto.subtle)throw new Error('Use HTTPS or http://localhost:8000 for this demo.');
  const near={lat:18.52+(Math.random()-.5)*.02,lng:73.85+(Math.random()-.5)*.02};
  const a=await api('/api/eval/actors',{method:'POST',data:{riders:1,restaurants:1,customers:1,near,rider_capacity:2}});
  state.actors={rider:a.riders[0],restaurant:a.restaurants[0],customer:a.customers[0]};state.riderPosition=near;state.key=crypto.randomUUID();state.event=crypto.randomUUID();notify('Demo actors created.');
}));
async function createOrder(replay=false){
  const a=state.actors;if(!state.payload){const total=Number($('total').value);if(!Number.isFinite(total)||total<=0)throw new Error('Enter a positive order total.');const pickup={...state.riderPosition};state.payload={restaurant_id:a.restaurant.id,total,pickup,dropoff:{lat:pickup.lat+.006,lng:pickup.lng+.008}};}
  const result=await api('/api/orders',{method:'POST',actor:a.customer,headers:{'Idempotency-Key':state.key},data:state.payload});
  if(replay && result.id!==state.order.id)throw new Error('Idempotency verification failed: returned a different order.');
  if(!state.order) {state.order={...result,pickup:state.payload.pickup,dropoff:state.payload.dropoff};render();startPolling();void track();}
  await refresh();notify(replay?'Idempotency verified: same order returned.':'Order created.');
}
$('order-form').addEventListener('submit',run(()=>createOrder()));$('replay').addEventListener('click',run(()=>createOrder(true)));
$('pay').addEventListener('click',run(async()=>{
  const body=JSON.stringify({id:state.event,type:'payment.succeeded',data:{order_id:state.order.id,amount:state.order.total}});
  const timestamp=String(Math.floor(Date.now()/1000)), encoder=new TextEncoder();
  const key=await crypto.subtle.importKey('raw',encoder.encode(MOCK_WEBHOOK_KEY),{name:'HMAC',hash:'SHA-256'},false,['sign']);
  const signature=Array.from(new Uint8Array(await crypto.subtle.sign('HMAC',key,encoder.encode(`${timestamp}.${body}`))),x=>x.toString(16).padStart(2,'0')).join('');
  try {
    await api('/api/payments/webhook',{method:'POST',raw:body,headers:{'X-Signature':`t=${timestamp},v1=${signature}`}});
  } catch (error) {
    // A retry can correctly receive 409 after a response was lost. Never
    // assume success: require the authenticated order to be actually PAID.
    if(error.status !== 409) throw error;
    await refresh();
    if(state.order.payment_status !== 'PAID') throw error;
  }
  await refresh();notify('Mock payment confirmed. No money was charged.');
}));
async function updateStatus(status,actor){await api(orderPath('/status'),{method:'POST',actor,data:{status}});await refresh();notify(`Order ${label(status)}.`);}
$('accept-food').addEventListener('click',run(()=>updateStatus('ACCEPTED',state.actors.restaurant)));
$('ready').addEventListener('click',run(async()=>{await ping();await updateStatus('READY',state.actors.restaurant);}));
$('cancel').addEventListener('click',run(async()=>{if(!confirm('Cancel this synthetic order?'))return;await updateStatus('CANCELLED',state.order.status==='READY'?state.actors.restaurant:state.actors.customer);}));
$('accept-offer').addEventListener('click',run(async()=>{
  const offer=state.offer;try{const data=await api(riderPath(`/offers/${encodeURIComponent(offer.offer_id)}/accept`),{method:'POST',actor:state.actors.rider});applySnapshot(data.order);notify('Rider accepted the offer.');}catch(error){state.offer=null;await refresh().catch(()=>{});throw error;}
}));
$('pickup').addEventListener('click',run(()=>updateStatus('PICKED_UP',state.actors.rider)));
$('move').addEventListener('click',run(async()=>{state.movement=Math.min(1,state.movement+.25);const a=state.order.pickup,b=state.order.dropoff;state.riderPosition={lat:a.lat+(b.lat-a.lat)*state.movement,lng:a.lng+(b.lng-a.lng)*state.movement};await ping();await refresh();notify(`Synthetic rider movement: ${Math.round(state.movement*100)}% of the coordinate path.`);}));
$('deliver').addEventListener('click',run(async()=>{state.riderPosition={...state.order.dropoff};await ping();await updateStatus('DELIVERED',state.actors.rider);}));
$('reconnect').addEventListener('click',run(async()=>{await refresh();void track();}));
$('support-form').addEventListener('submit',run(async()=>{const question=$('question').value.trim();if(!question)return;const result=await api('/api/support/ask',{method:'POST',actor:state.actors.customer,data:{order_id:state.order.id,question}});$('answer').textContent=result.answer;log(`Support: ${label(result.delay_reason)}`);}));
$('reset').addEventListener('click',run(async()=>{stopPolling();stopStream();Object.assign(state,{actors:null,order:null,payload:null,key:null,event:null,offer:null,streamLabel:'Idle',lastPing:0,movement:0,riderPosition:null});$('answer').textContent='Create an order to ask about its status or delay.';$('total').value='249';$('question').value='Where is my order?';$('activity-log').replaceChildren();notify('Demo reset. Previous synthetic records remain in the database.');}));
document.querySelectorAll('.sidebar nav a').forEach(link=>link.addEventListener('click',()=>{document.querySelectorAll('.sidebar nav a').forEach(item=>item.classList.toggle('current',item===link));}));
window.addEventListener('resize',()=>drawPlot(state.order));window.addEventListener('pagehide',()=>{stopPolling();stopStream();});
async function health(){try{const result=await api('/health');if(result.status!=='ok')throw new Error('Unexpected health response');$('health-badge').className='connection healthy';$('health-badge').innerHTML='<i></i> API healthy';}catch(error){$('health-badge').className='connection unhealthy';$('health-badge').innerHTML='<i></i> API unavailable';log(`Health check: ${error.message}`,true);}}
render();void health();
