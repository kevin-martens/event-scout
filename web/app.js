"use strict";
const $=s=>document.querySelector(s);
const state={tab:"discover",view:"home",undo:null,busy:false,seq:0};
function el(tag,text="",cls=""){const n=document.createElement(tag);n.textContent=text;n.className=cls;return n;}
function btn(txt,fn,cls=""){const n=el("button",txt,cls);n.type="button";n.onclick=fn;return n;}
async function api(path,body){
 const r=await fetch(path,body?{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)}:{});
 const data=await r.json(); if(!r.ok)throw Error(data.error||"Request failed"); return data;
}
function fmt(v){return new Date(v+"T00:00:00Z").toLocaleDateString(undefined,{timeZone:"UTC",day:"numeric",month:"short",year:"numeric"});}
async function vote(id,choice,reason=""){
 if(state.busy)return;state.busy=true;
 const n=$(".deck .card");
 if(n&&["save","pass"].includes(choice))n.classList.add(choice==="save"?"right":"left");
 try{await Promise.all([api("/api/feedback",{id,choice,reason}),new Promise(r=>setTimeout(r,150))]);state.undo=choice==="reset"?null:id;await load();}
 catch(e){$("#status").textContent=e.message;}finally{n?.classList.remove("left","right");state.busy=false;}
}
function swipe(n,e,intent){
 let start=null;
 function reset(){start=null;n.classList.remove("dragging");n.style.removeProperty("transform");intent.textContent="";}
 n.onpointerdown=ev=>{if(ev.isPrimary&&ev.button===0&&!state.busy&&!ev.target.closest("button,a")){start=[ev.clientX,ev.clientY];n.setPointerCapture(ev.pointerId);}};
 n.onpointermove=ev=>{if(!start)return;const dx=ev.clientX-start[0],dy=ev.clientY-start[1];if(Math.abs(dy)>Math.abs(dx)+12&&!n.classList.contains("dragging"))return reset();if(Math.abs(dx)<5)return;n.classList.add("dragging");n.style.transform="translateX("+dx+"px) rotate("+dx/20+"deg)";intent.textContent=Math.abs(dx)<28?"":dx>0?"♥ Save":"× Pass";};
 n.onpointercancel=reset;n.onpointerup=ev=>{if(!start)return;const dx=ev.clientX-start[0],dy=ev.clientY-start[1];reset();if(Math.abs(dx)>Math.min(85,n.offsetWidth*.2)&&Math.abs(dx)>Math.abs(dy))vote(e.id,dx>0?"save":"pass");};
}
function card(e,deck){
 const n=el("article","","card"),art=el("div","","art"),body=el("div","","body"),intent=el("span","","intent");
 if(e.image){const im=new Image();im.alt="";im.draggable=false;im.loading=deck?"eager":"lazy";im.referrerPolicy="no-referrer";im.onerror=()=>im.remove();im.src=e.image;art.append(im);}
 const duration=e.start?fmt(e.start)+(e.end!==e.start&&e.end?" – "+fmt(e.end):""):"Date to confirm";
 art.append(el("span",duration,"date"),intent);
 body.append(el("div",[e.kind==="lead"?"Announcement":e.kind,e.place].filter(Boolean).join(" / "),"meta"),el("h2",e.title,"title"));
 const booking=[e.onsale&&"On sale "+fmt(e.onsale),e.deadline&&"Book by "+fmt(e.deadline),e.limited&&"Limited stock"].filter(Boolean);
 if(booking.length)body.append(el("div",booking.join(" · "),"dates"));
 if(e.summary)body.append(el("p",e.summary));
 if(e.tags.length)body.append(el("p",e.tags.join(" · "),"tags"));
 if(e.url){const a=el("a",e.source+" ↗");a.href=e.url;a.target="_blank";a.rel="noreferrer";body.append(a);}else body.append(el("small",e.source,"muted"));
 if(!deck)body.append(btn("Return to Discover",()=>vote(e.id,"reset")));
 n.append(art,body);if(deck)swipe(n,e,intent);return n;
}
function openTrip(t={}){
 const form=$("#trip form");form.reset();form.querySelector(".error").textContent="";
 const values={...t,latitude:t.coords?.[0],longitude:t.coords?.[1]};
 for(const [k,v] of Object.entries(values)){if(form.elements.namedItem(k))form.elements.namedItem(k).value=v??"";}
 $("#trip").showModal();
}
async function load(){
 const seq=++state.seq;
 try{
 const view=["saved","reviewed"].includes(state.tab)?state.tab:state.view;
 const data=await api("/api/feed?view="+encodeURIComponent(view));if(seq!==state.seq)return;
 $("h1").textContent=state.tab[0].toUpperCase()+state.tab.slice(1);
 for(const b of document.querySelectorAll("[data-tab]"))b.setAttribute("aria-pressed",b.dataset.tab===state.tab);
 const select=$("#view");select.hidden=state.tab!=="discover";select.replaceChildren(new Option("Home","home"),new Option("All regions","all"),...data.trips.map(t=>new Option(t.name,"trip:"+t.id)));select.value=state.view;
 $("#regions").replaceChildren(...data.regions.map(r=>new Option(r)));
 $("#sources div").replaceChildren(...data.sources.map(s=>el("p",s.name+" · "+s.note+" · "+new Date(s.checked).toLocaleString())));
 if(!data.sources.length)$("#sources div").append(el("p","Waiting for the first refresh."));
 const content=$("#content");content.replaceChildren();content.className="";
 $("#status").textContent=state.tab==="discover"?data.events.length+" finds to review":"";
 if(state.tab==="trips"){
 content.append(btn("＋ Add a trip",()=>openTrip(),"primary"));
 for(const t of data.trips){const row=el("article","","trip");row.append(el("h2",t.name),el("p",fmt(t.start)+" – "+fmt(t.end)+" · "+t.region));
 const controls=el("div","","secondary");controls.append(btn("Browse",()=>{state.view="trip:"+t.id;state.tab="discover";load();}),btn("Edit",()=>openTrip(t)),btn("Remove",async()=>{if(!confirm("Remove this trip?"))return;try{await api("/api/trips",{remove:t.id});if(state.view==="trip:"+t.id)state.view="home";await load();}catch(e){$("#status").textContent=e.message;}}));row.append(controls);content.append(row);}
 return;
 }
 const deck=state.tab==="discover";content.className=deck?"deck":"grid";
 if(!data.events.length)content.append(el("p",deck?"You’re caught up. Try All regions or check Source status.":"No finds here yet.","empty"));
 if(deck&&data.events.length){const e=data.events[0];content.append(card(e,true));const actions=el("div","","actions");
 actions.append(btn("× Pass",()=>vote(e.id,"pass"),"negative"),btn("Skip",()=>vote(e.id,"skip")),btn("♥ Save",()=>vote(e.id,"save"),"primary"));
 const extras=el("div","","secondary");extras.append(btn("Bad date",()=>vote(e.id,"pass","date")),btn("Too far",()=>vote(e.id,"pass","distance")));content.append(actions,extras);
 }else if(!deck)content.append(...data.events.map(e=>card(e,false)));
 if(deck&&state.undo)content.append(btn("Undo last choice",()=>vote(state.undo,"reset")));
 }catch(e){$("#status").textContent=e.message;}
}
for(const b of document.querySelectorAll("[data-tab]"))b.onclick=()=>{state.tab=b.dataset.tab;load();};
$("#view").onchange=e=>{state.view=e.target.value;load();};
$("#add").onclick=()=>{$("#find form").reset();$("#find .error").textContent="";$("#find").showModal();};
$("#polop").onclick=()=>{const f=$("#trip form").elements;for(const [k,v] of Object.entries({name:"Costa Blanca",region:"costa-blanca",latitude:38.622,longitude:-.130,radius:55}))f.namedItem(k).value=v;$("#trip details").open=true;};
for(const b of document.querySelectorAll(".close"))b.onclick=()=>b.closest("dialog").close();
for(const [id,path] of [["trip","trips"],["find","add"]]){
 const dialog=document.getElementById(id),form=dialog.querySelector("form");
 form.onsubmit=async ev=>{ev.preventDefault();const b=form.querySelector(".primary");b.disabled=true;try{await api("/api/"+path,Object.fromEntries(new FormData(form)));dialog.close();await load();}catch(e){form.querySelector(".error").textContent=e.message;}finally{b.disabled=false;}};
}
load();
