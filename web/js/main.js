import {state,setState,bindRenderer} from "./state.js";
import {apiGet,apiPost,apiPatch,apiDelete,apiUploadTask,apiDownload,errorMessage,ERROR_TEXT} from "./api.js";
import {el,localTime,DEFECT} from "./format.js";
import {renderList,filteredCandidates} from "./list.js";
import {renderReview,selectedCandidate,loadForm,safeGet,safeSet,formHasChanges} from "./review.js";
import {renderCalibration} from "./calibrate.js";
import {clearPixelDifference} from "./pixel-difference.js";
import {initViewer,resetViewer,fitView,zoomBy,zoomTo,focusCandidate,scheduleRender} from "./viewer.js";

const app=document.querySelector("#app"),connection=document.querySelector("#connection");
let homeUploadReady=false;
let taskLoadSerial=0;
let sampleSaveState={open:false,busy:false,error:null,form:null};
function storageRead(key,fallback){try{const v=localStorage.getItem(key);return v?JSON.parse(v):fallback;}catch{return fallback;}}
function storageWrite(key,value){try{localStorage.setItem(key,JSON.stringify(value));}catch{}}
const storedRecentTasks=storageRead("pcb.recent_tasks",[]);state.home.recentTasks=Array.isArray(storedRecentTasks)?storedRecentTasks:[];
function setConnection(ok){connection.className=ok?"connection online":"connection offline";connection.textContent=ok?"本地服务已连接":"后端未连接";}
function pathFor(id){return "/api/tasks/"+encodeURIComponent(id);}
function addRecent(task){const arr=state.home.recentTasks.filter(x=>x.task_id!==task.task_id);arr.unshift({task_id:task.task_id,name:task.name,updated_at:task.updated_at,status:task.status});state.home.recentTasks=arr.slice(0,10);storageWrite("pcb.recent_tasks",state.home.recentTasks);}
function removeRecent(id){state.home.recentTasks=state.home.recentTasks.filter(x=>x.task_id!==id);storageWrite("pcb.recent_tasks",state.home.recentTasks);}
function setUrl(id,replace=false){const url=id?"/?task="+encodeURIComponent(id):"/";history[replace?"replaceState":"pushState"](null,"",url);}
function showBanner(text,type="info"){state.banner={text,type};}
function clearBanner(){state.banner=null;}
async function loadSamples(){try{const data=await apiGet("/api/samples");state.home.samples=data.samples||[];state.home.samplesError=null;}catch(e){state.home.samplesError=errorMessage(e);}renderSamples();}
function createTask(task){state.home.creating=false;state.home.createError=null;state.filter="all";state.banner=null;state.task=task;state.selectedId=null;state.formDirty=false;state.calibration={busy:false,proposal:null,error:null,disabled:false};state.manual={active:false,draft:null,formOpen:false};state.viewport={scale:1,tx:0,ty:0,fitted:true};state.images={template:null,aligned:null,missing:null,extra:null};state.canvasError=null;addRecent(task);setUrl(task.task_id);setState({view:"task"});loadImages(task);}
async function loadImages(task){
 if(!["ok","no_candidate"].includes(task.status))return;
 const {task_id:taskId}=task,round=task.detection.round;
 const isCurrent=()=>state.task?.task_id===taskId&&state.task.detection.round===round;
 try{
  const load=async url=>{
   if(!url)return null;
   const image=new Image();image.src=url;await image.decode();return image;
  };
  let browserComparison=false;
  const loadTemplate=async()=>{
   const response=await fetch(pathFor(taskId)+"/comparison/template.png");
   if(response.ok)return createImageBitmap(await response.blob());
   if(response.status===404&&(await response.json()).error?.code==="NOT_FOUND"){
    // 已运行的旧服务仍能提供原图和配准结果。
    browserComparison=true;return load(task.images.template.url);
   }
   throw new Error("无法载入模板图");
  };
  const [template,aligned,missing,extra]=await Promise.all([
   loadTemplate(),load(task.images.aligned_test_url),
   load(task.images.diff_missing_url),load(task.images.diff_extra_url),
  ]);
  if(!isCurrent())return;
  state.images={template,aligned,missing,extra,browserComparison};state.canvasError=null;scheduleRender();
 }catch{
  if(!isCurrent())return;
  state.canvasError="图像加载失败，请刷新重试";render();
 }
}
async function openTask(id,replace=false){if(state.formDirty&&!confirm("当前修改尚未保存，确定放弃吗？")){if(state.task)setUrl(state.task.task_id,true);return;}sampleSaveState={open:false,busy:false,error:null};const serial=++taskLoadSerial;state.filter="all";state.banner=null;resetViewer();state.viewport={scale:1,tx:0,ty:0,fitted:true};state.task=null;state.loadingTask=true;state.taskError=null;setUrl(id,replace);setState({view:"task"});try{const task=await apiGet(pathFor(id));if(serial!==taskLoadSerial)return;state.task=task;state.selectedId=null;state.formDirty=false;state.calibration={busy:false,proposal:null,error:null,disabled:false};state.manual={active:false,draft:null,formOpen:false};state.images={template:null,aligned:null,missing:null,extra:null};state.canvasError=null;addRecent(task);setState({loadingTask:false});loadImages(task);}catch(e){if(serial!==taskLoadSerial)return;state.taskError=e.code==="TASK_NOT_FOUND"?"该任务已不存在":errorMessage(e);if(e.code==="TASK_NOT_FOUND")removeRecent(id);setState({loadingTask:false});}}
function goHome(updateHistory=true){if(state.formDirty&&!confirm("当前修改尚未保存，确定放弃吗？")){if(!updateHistory&&state.task)setUrl(state.task.task_id,true);return;}sampleSaveState={open:false,busy:false,error:null};resetViewer();state.task=null;state.selectedId=null;state.formDirty=false;state.banner=null;state.home.creating=false;homeUploadReady=false;if(updateHistory)setUrl(null);++taskLoadSerial;setState({view:"home"});loadSamples();}
function selectCandidate(id){if(id===state.selectedId)return;if(state.formDirty&&!confirm("当前修改尚未保存，确定放弃吗？"))return;state.selectedId=id;loadForm(state.task.candidates.find(c=>c.id===id));render();const c=state.task.candidates.find(x=>x.id===id);focusCandidate(c);}
function updateCandidate(candidate){const list=state.task.candidates;const ix=list.findIndex(c=>c.id===candidate.id);if(ix>=0)list[ix]=candidate;else list.push(candidate);}
function commonTaskResponse(resp){if(resp.task)state.task=resp.task;else{if(resp.candidate)updateCandidate(resp.candidate);if(resp.revision!=null)state.task.revision=resp.revision;if(resp.counts)state.task.counts=resp.counts;if(resp.updated_at)state.task.updated_at=resp.updated_at;}addRecent(state.task);}
async function refreshAfterConflict(message="任务已被其他窗口修改，已刷新到最新状态"){const id=state.task.task_id;const selected=state.selectedId;try{state.task=await apiGet(pathFor(id));state.selectedId=state.task.candidates.some(c=>c.id===selected&&c.active)?selected:null;if(state.selectedId)loadForm(state.task.candidates.find(c=>c.id===state.selectedId));else state.formDirty=false;state.calibration.proposal=null;state.manual={active:false,draft:null,formOpen:false};addRecent(state.task);showBanner(message);render();loadImages(state.task);}catch(e){showBanner(errorMessage(e),"error");render();}}
function render(){if(state.view==="home"){renderHomeOptimized();return;}renderTask();}
bindRenderer(render);
function setHomeCreating(busy,uploadReady=homeUploadReady){state.home.creating=busy;homeUploadReady=uploadReady;const create=app.querySelector("#create-task");if(create){create.disabled=busy||!homeUploadReady;create.textContent=busy?"正在检查…":"开始检查";}app.querySelectorAll("#samples button").forEach(button=>{button.disabled=busy;});}
function renderHomeOptimized(){
 resetViewer();homeUploadReady=false;
 app.innerHTML=`<div class="workspace-heading"><div><div class="breadcrumb">工作区 <span>/</span> 检查任务</div><h1>检查任务</h1><p>上传一组图像开始复核，或从样例和最近任务继续。</p></div><span class="local-state"><i></i>本地工作区</span></div><div class="home-layout"><div class="home-main"><section class="card upload-card"><div class="section-heading"><div><h2>新建检查</h2><p>模板图作为合格参考，待检图为需要检查的电路板。</p></div><span class="file-rule">PNG · JPG · BMP · TIF</span></div><div class="upload-grid"><label class="dropzone" id="drop-template"><span class="drop-icon">＋</span><strong>模板图</strong><span class="slot-hint">合格参考图</span><span id="template-name">选择或拖放图像文件</span><input id="template-file" type="file" accept=".png,.jpg,.jpeg,.bmp,.tif,.tiff"></label><label class="dropzone" id="drop-test"><span class="drop-icon">＋</span><strong>待检图</strong><span class="slot-hint">待检查的图像</span><span id="test-name">选择或拖放图像文件</span><input id="test-file" type="file" accept=".png,.jpg,.jpeg,.bmp,.tif,.tiff"></label></div><div class="form-row"><div class="field"><label for="task-name">任务名称 <span class="subtle">可选</span></label><input id="task-name" maxlength="100" placeholder="留空则使用模板文件名"></div><div class="upload-limit">单张最大 20 MB</div></div><div id="create-error"></div><button id="create-task" class="btn primary" disabled>开始检查</button></section><section class="card recent-card"><div class="section-heading"><div><h2>最近任务</h2><p>当前浏览器记录的任务</p></div><span class="section-count">最多 10 条</span></div><div id="recent" class="recent-list"></div></section></div><aside class="home-side"><section class="card samples-card"><div class="section-heading"><div><h2>内置样例</h2><p>使用项目样例快速查看流程</p></div></div><div id="samples" class="sample-list"></div></section><section class="help-card"><div class="help-title">复核流程</div><div class="help-steps"><span>上传图像</span><i>→</i><span>检查候选</span><i>→</i><span>保存结论</span></div><p>在任务页可同步查看模板图与配准后的待检图。</p></section></aside></div>`;
 const inputs={template:app.querySelector("#template-file"),test:app.querySelector("#test-file")};
 const hintLabel=el("label","micro-option");
 const hintInput=el("input");hintInput.type="checkbox";hintInput.checked=Boolean(state.home.microHints);
 hintInput.addEventListener("change",()=>{state.home.microHints=hintInput.checked;});
 hintLabel.append(hintInput,document.createTextNode("附加孤立微点提示（1–4 像素，适用于上传和样例）"));
 app.querySelector("#create-error").before(hintLabel);
 const files={template:null,test:null};
 const errorText=app.querySelector("#create-error");
 const clearErrors=()=>{app.querySelectorAll(".slot-error").forEach(n=>n.remove());errorText.replaceChildren();};
 const refresh=()=>{for(const key of Object.keys(inputs)){const file=files[key],label=app.querySelector(key==="template"?"#template-name":"#test-name");label.textContent=file?`${file.name} · ${(file.size/1024).toFixed(1)} KB`:"选择或拖放图像文件";}setHomeCreating(state.home.creating,Boolean(files.template&&files.test));};
 for(const key of Object.keys(inputs)){
  const zone=app.querySelector(key==="template"?"#drop-template":"#drop-test");
  const setFile=file=>{files[key]=file||null;inputs[key].value="";clearErrors();refresh();};
  inputs[key].addEventListener("change",()=>setFile(inputs[key].files[0]));
  zone.addEventListener("dragover",event=>{event.preventDefault();zone.classList.add("drag");});
  zone.addEventListener("dragleave",()=>zone.classList.remove("drag"));
  zone.addEventListener("drop",event=>{event.preventDefault();zone.classList.remove("drag");setFile(event.dataTransfer.files[0]);});
 }
 app.querySelector("#create-task").addEventListener("click",async()=>{
  if(state.home.creating||!files.template||!files.test)return;
  setHomeCreating(true,Boolean(files.template&&files.test));state.home.createError=null;
  const formData=new FormData();formData.append("template",files.template);formData.append("test",files.test);
  formData.append("micro_hints",String(hintInput.checked));
  const name=app.querySelector("#task-name").value.trim();if(name)formData.append("name",name);
  try{createTask(await apiUploadTask(formData));}
  catch(error){setHomeCreating(false,Boolean(files.template&&files.test));const details=error.details||{};let message=errorMessage(error);if(error.code==="SIZE_MISMATCH"&&details.template&&details.test)message=`模板图 ${details.template.width}×${details.template.height}，待检图 ${details.test.width}×${details.test.height}，请选择同一区域、同一尺寸的两张图。`;state.home.createError={code:error.code,message,field:details.field||null};errorText.replaceChildren(el("div","error-box",message));if(["IMAGE_DECODE_FAILED","UNSUPPORTED_FORMAT","FILE_TOO_LARGE"].includes(error.code)&&details.field){const slot=app.querySelector(details.field==="template"?"#drop-template":"#drop-test"),slotError=el("div","error-box",`${details.field==="template"?"模板图":"待检图"}：${message}`);slotError.classList.add("slot-error");slot.append(slotError);}}
 });
 renderSamples();
 const recent=app.querySelector("#recent"),statusLabels={ok:"已完成",no_candidate:"无候选",registration_failed:"配准失败",error:"检测出错"};
 if(!state.home.recentTasks.length)recent.append(el("div","empty card","还没有最近任务。新建任务后会显示在这里。"));
 for(const item of state.home.recentTasks){const row=el("div","recent card"),meta=el("div","recent-main"),button=el("button","btn secondary","打开任务");meta.append(el("b","",item.name||item.task_id),el("small","",item.task_id),el("span","recent-date",`${item.updated_at?localTime(item.updated_at):""}${item.status?` · ${statusLabels[item.status]||item.status}`:""}`));button.addEventListener("click",()=>openTask(item.task_id));row.append(meta,button);recent.append(row);}
}
function renderSamples(){
 const samples=app.querySelector("#samples");
 if(!samples)return;
 samples.replaceChildren();
 if(state.home.samplesError){
  samples.append(el("div","error-box",state.home.samplesError));
  const retry=el("button","btn secondary","重试");retry.disabled=state.home.creating;retry.addEventListener("click",loadSamples);samples.append(retry);
 }else if(!state.home.samples.length){
  samples.append(el("div","empty","暂无内置样例。可将演示图对放入 data/samples/ 后重启服务。"));
 }else for(const sample of state.home.samples){
  const row=el("div","sample"),meta=el("div","sample-meta"),title=el("b","",sample.title);
  const categoryClass=({defect:"defect",zero:"zero",regfail:"regfail"})[sample.category]||"";
  const badge=el("span","badge "+categoryClass,({defect:"缺陷样例",zero:"零候选样例",regfail:"配准失败样例"})[sample.category]||"样例");
  const actions=el("div","sample-actions"),use=el("button","btn secondary","用此样例检查"),remove=el("button","btn sample-delete","删除");
  meta.append(title,document.createTextNode(" "),badge,el("p","",sample.description||""),el("small","subtle",sample.attribution||""));
  use.disabled=state.home.creating;remove.disabled=state.home.creating;
  use.addEventListener("click",async()=>{if(state.home.creating)return;setHomeCreating(true);try{createTask(await apiPost("/api/tasks/from-sample",{sample_id:sample.sample_id,micro_hints:Boolean(state.home.microHints)}));}catch(error){setHomeCreating(false);use.after(el("div","error-box",errorMessage(error)));}});
  remove.addEventListener("click",()=>{if(!state.home.creating)openSampleDeleteDialog(sample,remove);});
  actions.append(use,remove);row.append(meta,actions);samples.append(row);
 }
}
function openSampleDeleteDialog(sample,trigger){
 const overlay=el("div","manual-form sample-delete-overlay"),card=el("div","manual-card sample-delete-card");
 const heading=el("h3","","永久删除此样例？");heading.id="delete-sample-title";
 card.setAttribute("role","alertdialog");card.setAttribute("aria-modal","true");card.setAttribute("aria-labelledby","delete-sample-title");
 card.append(heading,el("p","sample-delete-warning","删除会永久移除数据！"),el("p","subtle",`“${sample.title}”将从内置样例列表中删除，对应且未被其他样例共用的图片文件也会从本地删除。已经创建的检查任务不会受影响。`));
 const actions=el("div","manual-actions"),cancel=el("button","btn secondary","取消"),confirmDelete=el("button","btn sample-delete-confirm","永久删除");
 cancel.type="button";confirmDelete.type="button";actions.append(cancel,confirmDelete);card.append(actions);overlay.append(card);app.append(overlay);
 const close=()=>{document.removeEventListener("keydown",onKeyDown);overlay.remove();trigger.disabled=state.home.creating;trigger.focus();};
 const onKeyDown=event=>{if(event.key==="Escape"){event.preventDefault();close();}};
 cancel.addEventListener("click",close);
 overlay.addEventListener("click",event=>{if(event.target===overlay)close();});
 document.addEventListener("keydown",onKeyDown);
 confirmDelete.addEventListener("click",async()=>{
  confirmDelete.disabled=true;cancel.disabled=true;confirmDelete.textContent="正在删除…";
  try{await apiDelete("/api/samples/"+encodeURIComponent(sample.sample_id));document.removeEventListener("keydown",onKeyDown);overlay.remove();await loadSamples();}
  catch(error){confirmDelete.disabled=false;cancel.disabled=false;confirmDelete.textContent="永久删除";card.append(el("div","error-box",errorMessage(error)));}
 });
 cancel.focus();
}
function taskBanner(){const t=state.task, s=t.status;if(state.banner)return state.banner;const message=t.status_detail?.message||"";if(s==="no_candidate")return{type:"info",text:"本轮未生成算法候选。可用“详细差异框”或“逐像素差异”检查两图，发现遗漏时使用“人工补框”。"};if(s==="registration_failed"){const suggestion=({LOW_SCORE:"两幅图内容差异过大，可能不是同一版型或同一区域。",LOW_OVERLAP:"重叠区域不足，请确认两图取景一致。",LOW_SHIFT_OVERFLOW:"整体偏移超出可配准范围。",TOO_MANY_CANDIDATES:"差异区域过多，可能是图对不匹配或成像条件差异过大。"})[t.status_detail?.reason_code];return{type:"error",text:[message||"配准未通过，无法可靠比对这两幅图。",suggestion].filter(Boolean).join(" ")};}if(s==="error")return{type:"error",text:message||"检测过程出现错误。"};return null;}
function renderTask(){if(state.loadingTask){app.innerHTML=`<div class="loading">正在加载任务…</div>`;return;}if(state.taskError||!state.task){app.replaceChildren();const box=el("div","error-page");box.append(el("h1","","无法打开任务"),el("p","",state.taskError||"任务数据为空"));const b=el("button","btn primary","返回首页");b.addEventListener("click",goHome);box.append(b);app.append(box);return;}const t=state.task,c=t.counts||{},statusText=({ok:`已生成候选 · ${c.active_total??0} 个`,no_candidate:"未生成算法候选",registration_failed:"配准未通过",error:"检测出错"})[t.status]||t.status;app.innerHTML=`<div class="task-head"><div class="task-title"><div class="eyebrow">任务复核</div><h1 id="task-name-title"></h1><div class="task-meta" id="task-id-line"></div></div><div class="task-actions"><span class="status-pill" id="status-pill"></span><button class="btn secondary" id="export-task">导出 CSV</button><button class="btn secondary" id="home-button">返回首页</button></div></div><div class="countbar" id="counts"></div><div id="banner-slot"></div><div id="failure-template"></div><div class="workbench" id="workbench"><section class="panel"><div class="panel-head"><b>候选列表</b><span class="subtle" id="candidate-summary"></span></div><div class="candidate-list" id="candidate-list"></div></section><section class="panel center-panel"><div class="toolbar"><button id="fit" class="btn secondary">适应窗口</button><button id="one" class="btn secondary">1:1</button><button id="plus" class="btn secondary">＋</button><button id="minus" class="btn secondary">－</button><span class="tool-spacer"></span><label class="subtle" for="overlay-mode">对比图层</label><select id="overlay-mode"><option value="detail">详细差异框</option><option value="pixels">逐像素差异</option><option value="off">仅原图与框</option><option value="all">候选证据（全部）</option><option value="missing">候选证据（缺铜）</option><option value="extra">候选证据（多余铜）</option></select><label class="subtle" for="opacity">透明度</label><input id="opacity" type="range" min="0" max="100" value="60"><button id="manual-toggle" class="btn secondary" aria-pressed="false">人工补框 B</button></div><div id="manual-hint" class="manual-hint" hidden>在任一画布上拖动框选遗漏区域，按 Esc 取消</div><div id="detail-summary" hidden><span>浅青色框 · 补充差异</span><output id="detail-count" aria-live="polite"></output><button type="button" class="btn secondary" id="detail-retry" hidden>重试</button></div><div class="pixel-tools" hidden><label class="pixel-threshold-label" for="min-delta">最小灰度差</label><button type="button" class="pixel-step" id="min-delta-down" aria-label="减小最小灰度差">−</button><input id="min-delta" class="pixel-threshold" type="range" min="1" max="255" step="1" value="1" aria-label="最小灰度差"><button type="button" class="pixel-step" id="min-delta-up" aria-label="增加最小灰度差">+</button><output id="min-delta-value" class="pixel-threshold-value" aria-live="polite">1</output><label><input id="pixel-boxes" type="checkbox">显示全部候选框</label><output id="pixel-count"></output><button type="button" class="btn secondary" id="pixel-retry" hidden>重试差异图</button></div><div class="legend"><span id="legend-red"></span><span id="legend-blue"></span></div><div id="canvas-error"></div><div class="view-stack"><section class="canvas-unit"><header class="canvas-unit-head"><span class="canvas-index">01</span><span class="canvas-heading"><b>模板图</b><small id="template-caption">合格参考图</small></span><span class="view-state reference">参考基准</span></header><div class="canvas-wrap"><canvas id="canvas-template"></canvas><span class="canvas-label">模板参考图</span><span class="canvas-loading" id="loading-template">正在加载图像…</span><span class="zoom-corner">100%</span></div></section><div class="sync-bridge"><span class="sync-symbol">⇅</span><span>双画布同步视图</span><i></i><small id="sync-dimensions">共用缩放与平移</small></div><section class="canvas-unit"><header class="canvas-unit-head"><span class="canvas-index inspection">02</span><span class="canvas-heading"><b>配准后的待检图</b><small id="aligned-caption">与模板图对齐</small></span><span class="view-state aligned">已对齐</span></header><div class="canvas-wrap"><canvas id="canvas-aligned"></canvas><span class="canvas-label">配准后待检图</span><span class="canvas-loading" id="loading-aligned">正在加载图像…</span><span class="zoom-corner">100%</span></div></section></div></section><section class="panel right-panel"><div class="detail" id="review-panel"></div><div class="calibration detail" id="calibration"></div></section></div><div id="manual-modal"></div>`;
 app.querySelector("#task-name-title").textContent=t.name;app.querySelector("#task-id-line").textContent=`${t.task_id} · 修订号 rev ${t.revision}`;app.querySelector("#status-pill").textContent=statusText;app.querySelector("#status-pill").classList.add(["ok","no_candidate","registration_failed","error"].includes(t.status)?t.status:"error");app.querySelector("#counts").textContent=`待复核 ${c.pending??0} · 已确认 ${c.confirmed??0} · 已驳回 ${c.rejected??0} · 人工 ${c.manual??0}${c.inactive?` · 已归档 ${c.inactive}`:""}`;app.querySelector("#candidate-summary").textContent=`${c.active_total??0} 条有效记录`;app.querySelector("#template-caption").textContent=`${t.images.template.filename||"模板参考图"} · ${t.images.template.width} × ${t.images.template.height}`;app.querySelector("#aligned-caption").textContent=`${t.images.test?.filename||"待检图"} 经配准后与模板对齐`;app.querySelector("#sync-dimensions").textContent=`${t.images.template.width} × ${t.images.template.height} · 同步缩放 / 平移`;
 const banner=taskBanner();if(banner){const bn=el("div","banner"+(banner.type==="error"?" error":""));bn.append(el("span","",banner.text));if(["registration_failed","error"].includes(t.status)){const back=el("button","btn secondary","重新选择图对");back.addEventListener("click",goHome);bn.append(document.createTextNode(" "),back);}else if(state.banner){const close=el("button","btn secondary","关闭");close.addEventListener("click",()=>{clearBanner();render();});bn.append(close);}app.querySelector("#banner-slot").append(bn);}
 if(["registration_failed","error"].includes(t.status)){app.querySelector("#workbench").hidden=true;const img=el("img");img.src=t.images.template.url;img.alt="模板原图";img.style="max-width:min(600px,100%);max-height:60vh;display:block;margin:20px auto;border-radius:10px";app.querySelector("#failure-template").append(img);}else{
 renderList(app.querySelector("#candidate-list"),selectCandidate);renderReview(app.querySelector("#review-panel"),reviewHandlers());renderCalibration(app.querySelector("#calibration"),{propose:proposeCalibration,rescreen:rescreen});
 initViewer({onSelect:selectCandidate,onError:()=>render(),onManual:box=>{if(!box){showBanner("框选区域太小（每边至少 3 像素），请重新框选","error");renderTask();return;}state.manual.formOpen=true;renderManualModal();}});
 }
 app.querySelector("#home-button").addEventListener("click",goHome);const exportBtn=app.querySelector("#export-task");if(["ok","no_candidate","registration_failed"].includes(t.status)){const saveSample=el("button","btn secondary","保存为内置样例");saveSample.type="button";saveSample.addEventListener("click",()=>{sampleSaveState={open:true,busy:false,error:null,form:null};renderSaveSampleModal();});exportBtn.before(saveSample);}if(["registration_failed","error"].includes(t.status))exportBtn.hidden=true;exportBtn.addEventListener("click",exportCsv);
 for(const [id,fn]of [["fit",fitView],["plus",()=>zoomBy(1.25)],["minus",()=>zoomBy(1/1.25)]])app.querySelector("#"+id).addEventListener("click",fn);
 app.querySelector("#one").addEventListener("click",()=>zoomTo(1));
 const mode=app.querySelector("#overlay-mode"),opacity=app.querySelector("#opacity");mode.value=state.overlay.mode;opacity.value=Math.round(state.overlay.opacity*100);opacity.disabled=state.overlay.mode==="off";
 const threshold=app.querySelector("#min-delta"),thresholdValue=app.querySelector("#min-delta-value"),boxes=app.querySelector("#pixel-boxes");
 threshold.value=state.overlay.minDelta;thresholdValue.textContent=state.overlay.minDelta;boxes.checked=state.overlay.showBoxes;
 const syncLayers=()=>{
  const pixels=mode.value==="pixels";
  app.querySelector(".pixel-tools").hidden=!pixels;
  app.querySelector("#detail-summary").hidden=mode.value!=="detail";
  app.querySelector(".legend").hidden=["detail","off"].includes(mode.value);
  app.querySelector("#legend-red").textContent=pixels?"待检图变亮":"缺铜（待检图少铜）";
  app.querySelector("#legend-blue").textContent=pixels?"待检图变暗":"多余铜（待检图多铜）";
  app.querySelector("#aligned-caption").textContent=pixels?"红蓝显示与模板的逐像素灰度差":`${t.images.test?.filename||"待检图"} 经配准后与模板对齐`;
  opacity.disabled=["detail","off"].includes(mode.value);
 };
 mode.addEventListener("change",()=>{state.overlay.mode=mode.value;syncLayers();scheduleRender();});
 threshold.addEventListener("input",()=>{thresholdValue.textContent=threshold.value;});
 for(const [id,step] of [["min-delta-down",-1],["min-delta-up",1]])app.querySelector("#"+id).addEventListener("click",()=>{if(step<0)threshold.stepDown();else threshold.stepUp();threshold.dispatchEvent(new Event("input",{bubbles:true}));threshold.dispatchEvent(new Event("change",{bubbles:true}));});
 threshold.addEventListener("change",()=>{
  if(threshold.value!==""&&threshold.validity.valid)state.overlay.minDelta=threshold.valueAsNumber;
  threshold.value=state.overlay.minDelta;thresholdValue.textContent=state.overlay.minDelta;scheduleRender();
 });
 boxes.addEventListener("change",()=>{state.overlay.showBoxes=boxes.checked;scheduleRender();});
 app.querySelector("#pixel-retry").addEventListener("click",()=>{clearPixelDifference();scheduleRender();});
 syncLayers();
 opacity.addEventListener("input",()=>{state.overlay.opacity=Number(opacity.value)/100;scheduleRender();});
 const manualButton=app.querySelector("#manual-toggle"),manualHint=app.querySelector("#manual-hint");
 const syncManualTools=()=>{manualButton.classList.toggle("primary",state.manual.active);manualButton.setAttribute("aria-pressed",String(state.manual.active));manualButton.textContent=state.manual.active?"退出人工补框 B":"人工补框 B";manualHint.hidden=!state.manual.active;app.querySelectorAll(".canvas-wrap").forEach(wrap=>wrap.classList.toggle("manual-active",state.manual.active));};
 manualButton.addEventListener("click",()=>{if(state.manual.formOpen)return;state.manual.active=!state.manual.active;state.manual.draft=null;syncManualTools();scheduleRender();});syncManualTools();if(state.canvasError){const er=el("div","error-box",state.canvasError),retry=el("button","btn secondary","重试图像");retry.addEventListener("click",()=>loadImages(state.task));er.append(" ",retry);app.querySelector("#canvas-error").append(er);}if(state.manual.formOpen)renderManualModal();else if(sampleSaveState.open)renderSaveSampleModal();}
function renderManualModal(){const target=app.querySelector("#manual-modal");if(!target)return;target.replaceChildren();const b=state.manual.draft;if(!b)return;const overlay=el("div","manual-form"),card=el("div","manual-card");card.setAttribute("role","dialog");card.setAttribute("aria-modal","true");card.setAttribute("aria-labelledby","manual-title");const title=el("h3","","补录人工候选");title.id="manual-title";card.append(title,el("p","subtle",`坐标 ${b.x1.toFixed(1)}, ${b.y1.toFixed(1)} – ${b.x2.toFixed(1)}, ${b.y2.toFixed(1)} · ${(b.x2-b.x1).toFixed(1)} × ${(b.y2-b.y1).toFixed(1)} px`));const type=el("select");type.append(new Option("（请选择缺陷类型）",""));for(const [v,label]of Object.entries(DEFECT))type.append(new Option(label,v));const note=el("textarea");note.maxLength=500;note.placeholder="补充备注（可选）";const noteCount=el("span","subtle","0/500");note.addEventListener("input",()=>{noteCount.textContent=`${note.value.length}/500`;});const noteField=el("div","field"),noteLabel=el("label","","备注（可选）");noteLabel.append(" ",noteCount);noteField.append(noteLabel,note);const reviewer=el("input");reviewer.maxLength=50;reviewer.value=safeGet("pcb.reviewer");reviewer.placeholder="复核人";reviewer.addEventListener("change",()=>safeSet("pcb.reviewer",reviewer.value));const addField=(name,input)=>{const f=el("div","field"),l=el("label","",name);f.append(l,input);card.append(f);};addField("缺陷类型",type);card.append(noteField);addField("复核人",reviewer);const actions=el("div","manual-actions"),cancel=el("button","btn secondary","取消"),save=el("button","btn primary","确认补录");cancel.addEventListener("click",()=>{state.manual.formOpen=false;state.manual.draft=null;renderTask();});save.addEventListener("click",async()=>{if(!type.value){card.append(el("div","error-box","请选择缺陷类型"));type.focus();return;}save.disabled=true;try{const r=await apiPost(pathFor(state.task.task_id)+"/candidates",{expected_revision:state.task.revision,bbox:b,defect_type:type.value,note:note.value,reviewer:reviewer.value});commonTaskResponse(r);state.manual={active:false,draft:null,formOpen:false};state.selectedId=r.candidate.id;loadForm(r.candidate);state.formDirty=false;showBanner(`已补录人工候选 ${r.candidate.id}`);render();loadImages(state.task);}catch(e){save.disabled=false;if(e.code==="REVISION_CONFLICT"){state.manual.formOpen=false;await refreshAfterConflict("任务已被其他窗口修改，已刷新，请重新框选");}else card.append(el("div","error-box",errorMessage(e)));}});actions.append(cancel,save);card.append(actions);overlay.append(card);target.append(overlay);type.focus();}
function reviewHandlers(){return{change:patch=>{state.form={...state.form,...patch};if(patch.status&&patch.status!=="confirmed")state.form.defect_type="";state.formDirty=formHasChanges();const panel=app.querySelector("#review-panel");if(patch.status){renderReview(panel,reviewHandlers());}else{const save=panel.querySelector(".btn.primary");if(save)save.disabled=!state.formDirty;if(state.formDirty&&!panel.querySelector(".info-box"))panel.prepend(el("div","info-box","有未保存的修改"));else if(!state.formDirty)panel.querySelector(".info-box")?.remove();}},save:saveReview,delete:deleteCandidate};}
async function saveReview(){const c=selectedCandidate();if(!c)return;if(state.form.status==="confirmed"&&!state.form.defect_type){state.saving=false;render();const panel=app.querySelector("#review-panel");if(panel){const actions=panel.querySelector(".tool-group");if(actions)actions.before(el("div","error-box review-validation","确认缺陷前请选择缺陷类型"));}return;}state.saving=true;render();try{const r=await apiPatch(pathFor(state.task.task_id)+"/candidates/"+encodeURIComponent(c.id),{expected_revision:state.task.revision,review:{status:state.form.status,defect_type:state.form.status==="confirmed"?state.form.defect_type:null,note:state.form.note,reviewer:state.form.reviewer}});commonTaskResponse(r);loadForm(r.candidate);state.saving=false;showBanner("复核结果已保存");render();loadImages(state.task);}catch(e){state.saving=false;if(["REVISION_CONFLICT","CANDIDATE_INACTIVE"].includes(e.code))await refreshAfterConflict();else{showBanner(errorMessage(e),"error");render();}}}
async function deleteCandidate(){const c=selectedCandidate();if(!c||c.source!=="manual"||!confirm("确定删除这条人工补录的候选吗？"))return;try{const r=await apiDelete(pathFor(state.task.task_id)+"/candidates/"+encodeURIComponent(c.id)+"?expected_revision="+state.task.revision);state.task.candidates=state.task.candidates.filter(x=>x.id!==c.id);state.task.revision=r.revision;state.task.counts=r.counts;state.selectedId=null;state.formDirty=false;showBanner("人工候选已删除");render();}catch(e){if(e.code==="REVISION_CONFLICT")await refreshAfterConflict();else{showBanner(errorMessage(e),"error");render();}}}
async function exportCsv(){try{const r=await apiDownload(pathFor(state.task.task_id)+"/export.csv"),url=URL.createObjectURL(r.blob),a=el("a");a.href=url;a.download=r.filename||`review_${state.task.task_id}.csv`;document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);showBanner("复核清单已开始下载");render();}catch(e){showBanner(errorMessage(e),"error");render();}}
async function proposeCalibration(){state.calibration.expanded=true;state.calibration.busy=true;state.calibration.error=null;render();try{const r=await apiPost(pathFor(state.task.task_id)+"/calibration/propose",{expected_revision:state.task.revision});state.task.revision=r.revision;state.calibration.proposal=r.proposal;state.calibration.busy=false;render();}catch(e){state.calibration.busy=false;if(e.httpStatus===409&&e.message==="校准功能未启用"){state.calibration.proposal=null;state.calibration.error=null;state.calibration.disabled=true;}else state.calibration.error=errorMessage(e);render();}}
async function rescreen(){if(!confirm("将按新参数重新检测。当前算法候选会被归档（复核记录保留），人工补录不受影响。继续吗？"))return;state.calibration.busy=true;render();try{const r=await apiPost(pathFor(state.task.task_id)+"/rescreen",{expected_revision:state.task.revision,proposal_id:state.calibration.proposal.proposal_id});state.task=r;state.selectedId=null;state.formDirty=false;state.calibration={busy:false,proposal:null,error:null,disabled:false};state.manual={active:false,draft:null,formOpen:false};state.viewport={scale:1,tx:0,ty:0,fitted:true};showBanner("复筛完成：旧候选已归档，新候选已生成");state.images={template:null,aligned:null,missing:null,extra:null};addRecent(state.task);render();loadImages(state.task);}catch(e){state.calibration.busy=false;state.calibration.error=errorMessage(e);if(["CALIBRATION_INVALID","REVISION_CONFLICT"].includes(e.code)){state.calibration.proposal=null;try{state.task=await apiGet(pathFor(state.task.task_id));state.selectedId=state.task.candidates.some(c=>c.id===state.selectedId&&c.active)?state.selectedId:null;if(state.selectedId)loadForm(state.task.candidates.find(c=>c.id===state.selectedId));else state.formDirty=false;state.manual={active:false,draft:null,formOpen:false};state.images={template:null,aligned:null,missing:null,extra:null};addRecent(state.task);if(e.code==="REVISION_CONFLICT")showBanner("任务已被其他窗口修改，已刷新到最新状态");}catch(refreshError){showBanner(errorMessage(refreshError),"error");}}render();if(state.task&&!state.images.template)loadImages(state.task);}}
window.addEventListener("popstate",()=>{const id=new URLSearchParams(location.search).get("task");if(id)openTask(id,true);else goHome(false);});window.addEventListener("beforeunload",e=>{if(state.formDirty){e.preventDefault();e.returnValue="";}});window.addEventListener("keydown",event=>{
 if(state.view!=="task"||!state.task)return;
 if(event.key==="Escape"&&sampleSaveState.open&&!sampleSaveState.busy){sampleSaveState={open:false,busy:false,error:null,form:null};renderTask();return;}
 if(event.key==="Escape"&&state.manual.formOpen){state.manual.formOpen=false;state.manual.draft=null;renderTask();return;}
 const tag=document.activeElement?.tagName?.toLowerCase();
 if(["input","textarea","select"].includes(tag)||state.manual.formOpen)return;
 if(["1","2","3"].includes(event.key)&&state.selectedId){
  const status={"1":"pending","2":"confirmed","3":"rejected"}[event.key];
  reviewHandlers().change({status});
 }else if(event.key==="ArrowDown"||event.key==="ArrowUp"){
  const candidates=filteredCandidates(),index=candidates.findIndex(candidate=>candidate.id===state.selectedId);
  const next=event.key==="ArrowDown"?Math.min(candidates.length-1,index+1):Math.max(0,index<0?0:index-1);
  if(candidates[next])selectCandidate(candidates[next].id);
  event.preventDefault();
 }else if(event.key==="+"||event.key==="=")zoomBy(1.2);
 else if(event.key==="-")zoomBy(1/1.2);
 else if(event.key.toLowerCase()==="f")fitView();
 else if(event.key.toLowerCase()==="o"){
  const modes=["off","all","missing","extra"];
  state.overlay.mode=modes[(modes.indexOf(state.overlay.mode)+1)%modes.length];
  const mode=app.querySelector("#overlay-mode"),opacity=app.querySelector("#opacity");
  if(mode)mode.value=state.overlay.mode;
  if(opacity)opacity.disabled=state.overlay.mode==="off";
  scheduleRender();
 }else if(event.key.toLowerCase()==="b")app.querySelector("#manual-toggle")?.click();
 else if(event.key==="Escape"){
  if(state.manual.active){state.manual.active=false;state.manual.draft=null;renderTask();}
  else if(state.banner){state.banner=null;renderTask();}
 }
});async function boot(){try{await apiGet("/api/health");setConnection(true);}catch{setConnection(false);}const id=new URLSearchParams(location.search).get("task");if(id)openTask(id,true);else{render();loadSamples();}}
boot();



function renderSaveSampleModal(){
 const target=app.querySelector("#manual-modal");if(!target)return;target.replaceChildren();
 const overlay=el("div","manual-form"),card=el("div","manual-card");
 card.setAttribute("role","dialog");card.setAttribute("aria-modal","true");card.setAttribute("aria-labelledby","save-sample-title");
 const title=el("h3","","保存为内置样例");title.id="save-sample-title";
 card.append(title,el("p","subtle","保存当前任务的模板图和待检原图，之后可从首页内置样例重复检查。"));
 const titleInput=el("input");titleInput.maxLength=30;titleInput.value=sampleSaveState.form?.title??(state.task.name||"").slice(0,30);titleInput.placeholder="样例名称（最多 30 字）";
 const titleField=el("div","field"),titleLabel=el("label","","样例名称");titleField.append(titleLabel,titleInput);card.append(titleField);
 const category=el("select");
 for(const [value,label] of [["defect","缺陷样例"],["zero","无候选样例"],["regfail","配准失败样例"]])category.append(new Option(label,value));
 category.value=sampleSaveState.form?.category??(state.task.status==="no_candidate"?"zero":state.task.status==="registration_failed"?"regfail":"defect");
 const categoryField=el("div","field"),categoryLabel=el("label","","样例分类");categoryField.append(categoryLabel,category);card.append(categoryField);
 const description=el("textarea");description.maxLength=200;description.maxLength=200;description.value=sampleSaveState.form?.description??"";description.placeholder="补充说明（可选，最多 200 字）";
 const descriptionField=el("div","field"),descriptionLabel=el("label","","样例说明");descriptionField.append(descriptionLabel,description);card.append(descriptionField);
 const actions=el("div","manual-actions"),cancel=el("button","btn secondary","取消"),save=el("button","btn primary",sampleSaveState.busy?"正在保存…":"保存样例");
 cancel.type="button";save.type="button";cancel.disabled=sampleSaveState.busy;save.disabled=sampleSaveState.busy;
 cancel.addEventListener("click",()=>{sampleSaveState={open:false,busy:false,error:null,form:null};target.replaceChildren();});
 save.addEventListener("click",async()=>{
  const sampleTitle=titleInput.value.trim();
  if(!sampleTitle){sampleSaveState.error="请填写样例名称";renderSaveSampleModal();target.querySelector("input")?.focus();return;}
  sampleSaveState.form={title:sampleTitle,category:category.value,description:description.value.trim()};sampleSaveState.busy=true;sampleSaveState.error=null;renderSaveSampleModal();
  try{
   await apiPost(pathFor(state.task.task_id)+"/save-sample",{title:sampleTitle,category:category.value,description:description.value.trim()});
   sampleSaveState={open:false,busy:false,error:null,form:null};showBanner("已保存到内置样例，可从首页样例列表中使用");render();loadSamples();
  }catch(error){sampleSaveState.busy=false;sampleSaveState.error=errorMessage(error);renderSaveSampleModal();}
 });
 actions.append(cancel,save);card.append(actions);
 if(sampleSaveState.error)card.append(el("div","error-box",sampleSaveState.error));
 overlay.append(card);target.append(overlay);if(!sampleSaveState.busy)titleInput.focus();
}





