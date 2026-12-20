import {state} from "./state.js";
import {colorMask} from "./overlay.js";

let resizeObserver=null;
let renderFrame=0;
let manualCallback=null;
let selectCallback=null;
let canvasErrorCallback=null;
let spaceDown=false;
let keyboardReady=false;

export function imageToScreen(view,ix,iy){return{x:ix*view.scale+view.tx,y:iy*view.scale+view.ty};}
export function screenToImage(view,sx,sy){return{x:(sx-view.tx)/view.scale,y:(sy-view.ty)/view.scale};}

export function clampBox(box,width,height){
 const x1=Math.max(0,Math.min(width,Math.round(Math.min(box.x1,box.x2))));
 const y1=Math.max(0,Math.min(height,Math.round(Math.min(box.y1,box.y2))));
 const x2=Math.max(0,Math.min(width,Math.round(Math.max(box.x1,box.x2))));
 const y2=Math.max(0,Math.min(height,Math.round(Math.max(box.y1,box.y2))));
 if(x2-x1<3||y2-y1<3)return null;
 return{x1,y1,x2,y2};
}

export function hitTest(candidates,view,sx,sy){
 const point=screenToImage(view,sx,sy);
 const hits=candidates.filter(candidate=>{
  if(!candidate.active)return false;
  const b=candidate.bbox;
  return point.x>=b.x1&&point.x<b.x2&&point.y>=b.y1&&point.y<b.y2;
 });
 hits.sort((a,b)=>{
  const areaA=(a.bbox.x2-a.bbox.x1)*(a.bbox.y2-a.bbox.y1);
  const areaB=(b.bbox.x2-b.bbox.x1)*(b.bbox.y2-b.bbox.y1);
  return areaA-areaB||b.id.localeCompare(a.id,undefined,{numeric:true});
 });
 return hits[0]||null;
}

function activeCandidates(){return(state.task?.candidates||[]).filter(candidate=>candidate.active);}
function fitScale(canvas){return Math.min(canvas.clientWidth/state.task.images.template.width,canvas.clientHeight/state.task.images.template.height)*.96;}

export function focusCandidate(candidate){
 const canvas=document.querySelector("#canvas-template");
 if(!canvas||!candidate||!state.task)return;
 const scale=Math.max(state.viewport.scale,fitScale(canvas)*3),box=candidate.bbox;
 const centerX=(box.x1+box.x2)/2,centerY=(box.y1+box.y2)/2;
 state.viewport={scale,tx:canvas.clientWidth/2-centerX*scale,ty:canvas.clientHeight/2-centerY*scale,fitted:false};
 scheduleRender();
}

export function scheduleRender(){
 if(renderFrame)return;
 renderFrame=requestAnimationFrame(()=>{renderFrame=0;drawAll();});
}

async function drawCanvas(canvas,image){
 if(!canvas||!state.task)return;
 const cssWidth=canvas.clientWidth,cssHeight=canvas.clientHeight,dpr=window.devicePixelRatio||1;
 if(cssWidth<=0||cssHeight<=0)return;
 const pixelWidth=Math.round(cssWidth*dpr),pixelHeight=Math.round(cssHeight*dpr);
 if(canvas.width!==pixelWidth)canvas.width=pixelWidth;
 if(canvas.height!==pixelHeight)canvas.height=pixelHeight;
 canvas.style.width=`${cssWidth}px`;
 canvas.style.height=`${cssHeight}px`;
 const context=canvas.getContext("2d");
 context.setTransform(dpr,0,0,dpr,0,0);
 context.clearRect(0,0,cssWidth,cssHeight);
 context.fillStyle="#1f1f1f";
 context.fillRect(0,0,cssWidth,cssHeight);
 if(!image)return;
 const width=state.task.images.template.width,height=state.task.images.template.height;
 const {scale,tx,ty}=state.viewport;
 context.imageSmoothingEnabled=scale<=1;
 context.drawImage(image,0,0,width,height,tx,ty,width*scale,height*scale);
 const [missingTint,extraTint]=await Promise.all([colorMask(state.images.missing,"missing"),colorMask(state.images.extra,"extra")]);
 if(state.overlay.mode!=="off"){
  context.globalAlpha=state.overlay.opacity;
  if(["all","missing"].includes(state.overlay.mode)&&missingTint)context.drawImage(missingTint,0,0,width,height,tx,ty,width*scale,height*scale);
  if(["all","extra"].includes(state.overlay.mode)&&extraTint)context.drawImage(extraTint,0,0,width,height,tx,ty,width*scale,height*scale);
  context.globalAlpha=1;
 }
 for(const candidate of activeCandidates()){
  const box=candidate.bbox,a=imageToScreen(state.viewport,box.x1,box.y1),b=imageToScreen(state.viewport,box.x2,box.y2);
  const selected=candidate.id===state.selectedId,review=candidate.review?.status||"pending";
  const statusColor=review==="confirmed"?"#52c41a":review==="rejected"?"#8c8c8c":"#faad14";
  const color=candidate.source==="manual"?"#722ed1":statusColor;
  context.save();
  context.lineJoin="miter";
  context.setLineDash(review==="rejected"?[4,3]:[]);
  context.strokeStyle="#101712";
  context.lineWidth=(selected?3:1.5)+2;
  context.strokeRect(a.x+.5,a.y+.5,b.x-a.x,b.y-a.y);
  context.strokeStyle=color;
  context.lineWidth=selected?3:1.5;
  context.strokeRect(a.x+.5,a.y+.5,b.x-a.x,b.y-a.y);
  context.setLineDash([]);
  if(candidate.source==="manual"){
   context.fillStyle=statusColor;
   context.fillRect(a.x+2,a.y+2,5,5);
  }
  if(selected){
   context.font="12px system-ui, sans-serif";
   const labelWidth=context.measureText(candidate.id).width+12;
   const labelY=a.y>=20?a.y-20:a.y+2;
   context.fillStyle="#102e29";
   context.fillRect(a.x,labelY,labelWidth,18);
   context.fillStyle="#fff";
   context.fillText(candidate.id,a.x+6,labelY+13);
  }
  context.restore();
 }
 if(state.manual.draft){
  const a=imageToScreen(state.viewport,state.manual.draft.x1,state.manual.draft.y1),b=imageToScreen(state.viewport,state.manual.draft.x2,state.manual.draft.y2);
  context.fillStyle="rgba(114,46,209,.15)";
  context.strokeStyle="#722ed1";
  context.lineWidth=2;
  context.fillRect(a.x,a.y,b.x-a.x,b.y-a.y);
  context.strokeRect(a.x,a.y,b.x-a.x,b.y-a.y);
 }
}

function drawAll(){
 const zoom=`${Math.round(state.viewport.scale*100)}%`;
 document.querySelectorAll(".zoom-corner").forEach(label=>{label.textContent=zoom;});
 for(const [id,image] of [["loading-template",state.images.template],["loading-aligned",state.images.aligned]]){
  const label=document.getElementById(id);
  if(label){label.hidden=Boolean(image);label.textContent=state.canvasError?"图像加载失败":"正在加载图像…";}
 }
 Promise.all([
  drawCanvas(document.querySelector("#canvas-template"),state.images.template),
  drawCanvas(document.querySelector("#canvas-aligned"),state.images.aligned),
 ]).catch(()=>{
  const firstError=!state.canvasError;
  state.canvasError="图像加载失败，请刷新重试";
  const errorRoot=document.querySelector("#canvas-error");
  if(errorRoot&&!errorRoot.textContent)errorRoot.textContent=state.canvasError;
  document.querySelectorAll(".canvas-loading").forEach(label=>{label.hidden=false;label.textContent="图像加载失败";});
  if(firstError)canvasErrorCallback?.();
 });
}

function pointerPosition(event,canvas){
 const rect=canvas.getBoundingClientRect();
 return{x:event.clientX-rect.left,y:event.clientY-rect.top};
}

function installKeyboard(){
 if(keyboardReady)return;
 keyboardReady=true;
 const spaceHandler=event=>{
  const active=document.activeElement,tag=active?.tagName?.toLowerCase();
  if(event.code==="Space"&&!state.manual.active&&!event.repeat&&!active?.isContentEditable&&!(["input","textarea","select","button"].includes(tag))){spaceDown=true;document.body.classList.add("space-pan");event.preventDefault();}
 };
 window.addEventListener("keydown",spaceHandler);
 window.addEventListener("keyup",event=>{if(event.code==="Space"){spaceDown=false;document.body.classList.remove("space-pan");}});
 window.addEventListener("blur",()=>{spaceDown=false;document.body.classList.remove("space-pan");});
}

export function initViewer({onSelect,onManual,onError}){
 resizeObserver?.disconnect();
 selectCallback=onSelect;
 manualCallback=onManual;
 canvasErrorCallback=onError;
 installKeyboard();
 const canvases=[document.querySelector("#canvas-template"),document.querySelector("#canvas-aligned")].filter(Boolean);
 resizeObserver=new ResizeObserver(()=>{if(state.viewport.fitted)fitView();else scheduleRender();});
 canvases.forEach(canvas=>{
  resizeObserver.observe(canvas.parentElement);
  canvas.addEventListener("wheel",event=>{
   event.preventDefault();
   const point=pointerPosition(event,canvas),old=state.viewport.scale,minimum=fitScale(canvas)*.5;
   const scale=Math.max(minimum,Math.min(32,old*Math.exp(-event.deltaY*.0015)));
   state.viewport={scale,tx:point.x-(point.x-state.viewport.tx)*scale/old,ty:point.y-(point.y-state.viewport.ty)*scale/old,fitted:false};
   scheduleRender();
  },{passive:false});
  let drag=null;
  const imagePoint=event=>screenToImage(state.viewport,...Object.values(pointerPosition(event,canvas)));
  canvas.addEventListener("pointerdown",event=>{
   if(event.button!==0||state.manual.formOpen)return;
   canvas.setPointerCapture(event.pointerId);
   const point=pointerPosition(event,canvas);
   drag={clientX:event.clientX,clientY:event.clientY,lastX:event.clientX,lastY:event.clientY,startImage:imagePoint(event),moved:false,drawing:state.manual.active};
   if(drag.drawing)state.manual.draft={x1:drag.startImage.x,y1:drag.startImage.y,x2:drag.startImage.x,y2:drag.startImage.y};
   if(point.x<0||point.y<0)drag=null;
  });
  canvas.addEventListener("pointermove",event=>{
   if(!drag)return;
   if(drag.drawing&&!state.manual.active){drag=null;return;}
   const point=imagePoint(event);
   if(drag.drawing){
    const width=state.task.images.template.width,height=state.task.images.template.height;
    state.manual.draft={x1:Math.max(0,Math.min(width,Math.min(drag.startImage.x,point.x))),y1:Math.max(0,Math.min(height,Math.min(drag.startImage.y,point.y))),x2:Math.max(0,Math.min(width,Math.max(drag.startImage.x,point.x))),y2:Math.max(0,Math.min(height,Math.max(drag.startImage.y,point.y)))};
    scheduleRender();
    return;
   }
   if(Math.hypot(event.clientX-drag.clientX,event.clientY-drag.clientY)>3)drag.moved=true;
   if(drag.moved){
    state.viewport={...state.viewport,tx:state.viewport.tx+event.clientX-drag.lastX,ty:state.viewport.ty+event.clientY-drag.lastY,fitted:false};
    drag.lastX=event.clientX;drag.lastY=event.clientY;
    scheduleRender();
   }
  });
  canvas.addEventListener("pointerup",event=>{
   if(!drag)return;
   if(drag.drawing&&!state.manual.active){drag=null;return;}
   const current=drag;
   if(current.drawing){
    const point=imagePoint(event),width=state.task.images.template.width,height=state.task.images.template.height;
    const normalized={x1:Math.min(current.startImage.x,point.x),y1:Math.min(current.startImage.y,point.y),x2:Math.max(current.startImage.x,point.x),y2:Math.max(current.startImage.y,point.y)};
    state.manual.draft=clampBox(normalized,width,height);
    manualCallback?.(state.manual.draft);
    scheduleRender();
   }else if(!current.moved){
    const point=pointerPosition(event,canvas);
    selectCallback?.(hitTest(activeCandidates(),state.viewport,point.x,point.y)?.id||null);
   }
   drag=null;
  });
  canvas.addEventListener("pointercancel",()=>{if(drag?.drawing){state.manual.draft=null;manualCallback?.(null);scheduleRender();}drag=null;});
 });
 if(state.viewport.fitted)fitView();
 else scheduleRender();
}

export function fitView(){
 const canvas=document.querySelector("#canvas-template");
 if(!canvas||!state.task)return;
 const scale=fitScale(canvas),width=state.task.images.template.width,height=state.task.images.template.height;
 state.viewport={scale,tx:(canvas.clientWidth-width*scale)/2,ty:(canvas.clientHeight-height*scale)/2,fitted:true};
 scheduleRender();
}

export function zoomTo(scale){
 const canvas=document.querySelector("#canvas-template");
 if(!canvas)return;
 const old=state.viewport.scale,mx=canvas.clientWidth/2,my=canvas.clientHeight/2;
 state.viewport={scale,tx:mx-(mx-state.viewport.tx)*scale/old,ty:my-(my-state.viewport.ty)*scale/old,fitted:false};
 scheduleRender();
}

export function zoomBy(factor=1.25){
 const canvas=document.querySelector("#canvas-template");
 if(!canvas||!state.task)return;
 const old=state.viewport.scale,scale=Math.max(fitScale(canvas)*.5,Math.min(32,old*factor));
 zoomTo(scale);
}

export function resetViewer(){resizeObserver?.disconnect();resizeObserver=null;document.body.classList.remove("space-pan");spaceDown=false;}
