// Run with Node 18+; no external dependencies. Exercises the actual dashboard JS
// against an HTTP mock of the API with a minimal DOM fixture, not a real browser.
const vm = require('node:vm');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const assert = require('node:assert/strict');
const WEB = path.resolve(__dirname,'../app/web');
let order, actorCount=0, requestKey, paymentChecked=false, riderPos, supportChecked=false, replayCount=0;
const streams=new Set();
const customer={id:'customer-12345678',token:'customer-token'},restaurant={id:'restaurant-12345678',token:'restaurant-token'},rider={id:'rider-12345678',token:'rider-token',capacity:2};
function snapshot(){return {...order,order_id:order.id,rider_online:order.rider_id && order.status!=='DELIVERED' ? true:null,rider_location:order.rider_id&&order.status!=='DELIVERED'?{...riderPos,last_seen:new Date().toISOString()}:null,eta_minutes:order.status==='DELIVERED'?0:order.rider_id?4:null};}
function emit(){if(!order)return;for(const res of streams){res.write('event: tracking\ndata: '+JSON.stringify(snapshot())+'\n\n');if(['DELIVERED','CANCELLED'].includes(order.status))res.end();}}
const server=http.createServer(async(req,res)=>{
  const p=req.url;const chunks=[];for await(const c of req)chunks.push(c);const raw=Buffer.concat(chunks).toString();let data; if(raw)data=JSON.parse(raw);
  function send(x,status=200){res.writeHead(status,{'content-type':'application/json'});res.end(JSON.stringify(x));}
  function authorize(actor){assert.equal(req.headers.authorization,`Bearer ${actor.token}`);}
  try{
    const file={'/':'index.html','/ui-assets/style.css':'style.css','/ui-assets/dashboard.js':'dashboard.js'}[p];if(file){res.writeHead(200,{'content-type':file.endsWith('.html')?'text/html':file.endsWith('.css')?'text/css':'text/javascript'});return res.end(fs.readFileSync(path.join(WEB,file)));}
    if(p==='/health')return send({status:'ok'});
    if(p==='/api/eval/actors'){assert.equal(data.riders,1);assert.equal(data.rider_capacity,2);actorCount++;riderPos=data.near;return send({customers:[customer],restaurants:[restaurant],riders:[rider]});}
    if(p==='/api/orders'){authorize(customer);assert.equal(data.restaurant_id,restaurant.id);if(order){assert.equal(req.headers['idempotency-key'],requestKey);replayCount++;return send(order,201);}requestKey=req.headers['idempotency-key'];assert.ok(requestKey);order={id:'order-12345678',status:'PLACED',payment_status:'PENDING',total:data.total,pickup:data.pickup,dropoff:data.dropoff,rider_id:null};return send(order,201);}
    if(p==='/api/payments/webhook'){const fields=Object.fromEntries(req.headers['x-signature'].split(',').map(x=>x.split('=')));assert.equal(fields.v1,crypto.createHmac('sha256','whsec_aiopen_r2_test').update(fields.t+'.'+raw).digest('hex'));assert.equal(data.data.order_id,order.id);assert.equal(data.data.amount,order.total);paymentChecked=true;order.payment_status='PAID';if(process.env.MOCK_REPLAY_PAYMENT==='true')send({error:{code:409,message:'Payment event already processed'}},409);else send({processed:true,received:true,duplicate:false});return emit();}
    if(p===`/api/orders/${order?.id}/track`){authorize(customer);res.writeHead(200,{'content-type':'text/event-stream','cache-control':'no-cache'});streams.add(res);res.on('close',()=>streams.delete(res));emit();return;}
    if(p===`/api/orders/${order?.id}`){authorize(customer);return send(snapshot());}
    if(p===`/api/orders/${order?.id}/status`){authorize(['ACCEPTED','READY'].includes(data.status)?restaurant:rider);order.status=data.status;send(order);return emit();}
    if(p===`/api/riders/${rider.id}/location`){authorize(rider);riderPos=data;send({ok:true});return emit();}
    if(p===`/api/riders/${rider.id}/offers`){authorize(rider);return send({offers:order?.status==='READY'&&!order.rider_id?[{order_id:order.id,offer_id:'offer-12345678'}]:[]});}
    if(p===`/api/riders/${rider.id}/offers/offer-12345678/accept`){authorize(rider);order.rider_id=rider.id;send({accepted:true,order:snapshot()});return emit();}
    if(p==='/api/support/ask'){authorize(customer);assert.equal(data.order_id,order.id);supportChecked=true;return send({answer:`Your order status is ${order.status}.`,delay_reason:'delivery_travel'});}
    return send({error:{message:'Not found'}},404);
  }catch(e){console.error(e);if(!res.headersSent)send({error:{message:e.message}},500);else res.end();}
});
class Element {
  constructor(tag='div'){this.tag=tag;this.children=[];this.hidden=false;this.disabled=false;this.style={};this.handlers={};this.value='';this.textContent='';this.className='';this.attributes={};this.clientWidth=400;this.clientHeight=232;this.classList={toggle:()=>{},add:()=>{},remove:()=>{}};}
  addEventListener(name,cb){this.handlers[name]=cb;}
  append(...elements){this.children.push(...elements);for(const el of elements)el.parent=this;}
  prepend(el){this.children.unshift(el);el.parent=this;}
  remove(){if(this.parent)this.parent.children=this.parent.children.filter(x=>x!==this);}
  get lastElementChild(){return this.children.at(-1);}
  querySelector(selector){return this.children.find(x=>'.'+x.className===selector)||null;}
  replaceChildren(...children){this.children=children;}
  setAttribute(key,value){this.attributes[key]=value;}
}
const pause=ms=>new Promise(r=>setTimeout(r,ms));
async function until(predicate, label){for(let i=0;i<100;i++){if(predicate())return;await pause(100);}throw Error('Timeout: '+label);}
(async()=>{
  await new Promise(r=>server.listen(0,'127.0.0.1',r));
  const base=`http://127.0.0.1:${server.address().port}`;
  const html=fs.readFileSync(path.join(WEB,'index.html'),'utf8');const elements=Object.fromEntries([...html.matchAll(/id="([^"]+)"/g)].map(m=>[m[1],new Element()]));
  elements.timeline.children=Array.from({length:6},()=>new Element('span'));
  elements.total.value='249';elements.question.value='Where is my order?';
  const timers=new Set(), intervals=new Set();
  const ctx=vm.createContext({console, document:{getElementById:id=>elements[id],createElement:tag=>new Element(tag),querySelectorAll:()=>[]},window:{addEventListener:()=>{}},fetch:(p,opts)=>fetch(base+p,opts), crypto:crypto.webcrypto, AbortController, TextEncoder, TextDecoder, Date, Math, confirm:()=>true,
    setTimeout:(cb,ms)=>{const t=setTimeout(cb,ms);timers.add(t);return t;},clearTimeout, setInterval:(cb,ms)=>{const t=setInterval(cb,ms);intervals.add(t);return t;},clearInterval});
  const click=async(id,event='click')=>{assert.ok(!elements[id].disabled,id+' disabled');assert.ok(elements[id].handlers[event],id+' missing handler');await elements[id].handlers[event]({preventDefault(){}});};
  try{
    vm.runInContext(fs.readFileSync(path.join(WEB,'dashboard.js'),'utf8'),ctx);
    await until(()=>elements['health-badge'].className.includes('healthy'),'health');
    await click('setup');assert.equal(actorCount,1);await click('order-form','submit');assert.equal(order.status,'PLACED');
    await until(()=>elements['stream-state'].textContent==='Live','tracking');
    await click('pay');assert.ok(paymentChecked);assert.equal(order.payment_status,'PAID');assert.equal(elements['stat-payment'].textContent,'Paid');assert.match(elements.feedback.textContent,/Mock payment confirmed/);
    await click('replay');assert.equal(replayCount,1);await click('accept-food');assert.equal(order.status,'ACCEPTED');
    await click('ready');assert.equal(order.status,'READY');await until(()=>!elements['accept-offer'].disabled,'offer');await click('accept-offer');assert.equal(order.rider_id,rider.id);
    await click('pickup');assert.equal(order.status,'PICKED_UP');await click('move');assert.notDeepEqual(riderPos,order.pickup);
    await click('support-form','submit');assert.ok(supportChecked);assert.match(elements.answer.textContent,/PICKED_UP/);
    await click('deliver');assert.equal(order.status,'DELIVERED');assert.equal(elements['stat-status'].textContent,'Delivered');assert.equal(elements['stat-eta'].textContent,'0 min');
    await click('reset');assert.equal(elements['stat-status'].textContent,'Not started');
    console.log('Dashboard JS + mock HTTP regression passed: health, actor setup, create, HMAC payment/replay recovery, idempotency, dispatch, authenticated SSE, movement, support, delivery, reset.');
  }finally{for(const t of timers)clearTimeout(t);for(const t of intervals)clearInterval(t);for(const res of streams)res.end();server.close();server.closeAllConnections?.();}
})().catch(e=>{console.error(e);process.exitCode=1;});
