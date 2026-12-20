import {state} from "./state.js";
import {el,POLARITY,REVIEW,DEFECT} from "./format.js";

export function filteredCandidates(){
 const candidates=(state.task?.candidates||[]).filter(candidate=>candidate.active);
 const filtered=candidates.filter(candidate=>state.filter==="all"||(state.filter==="manual"?candidate.source==="manual":candidate.review?.status===state.filter));
 return filtered.sort((a,b)=>{
  if(a.source!==b.source)return a.source==="algorithm"?-1:1;
  if(a.source==="manual")return a.id.localeCompare(b.id,undefined,{numeric:true});
  return(b.score??-1)-(a.score??-1)||a.id.localeCompare(b.id,undefined,{numeric:true});
 });
}

export function renderList(root,onSelect){
 root.replaceChildren();
 const filters=[["all","全部"],["pending","待复核"],["confirmed","已确认"],["rejected","已驳回"],["manual","人工"]];
 const bar=el("div","filters");
 for(const [key,label]of filters){
  const count=(state.task.candidates||[]).filter(candidate=>candidate.active&&(key==="all"||(key==="manual"?candidate.source==="manual":candidate.review?.status===key))).length;
  const button=el("button","filter"+(state.filter===key?" active":""),`${label} ${count}`);
  button.type="button";button.setAttribute("aria-pressed",String(state.filter===key));
  button.addEventListener("click",()=>{state.filter=key;renderList(root,onSelect);});
  bar.append(button);
 }
 root.append(bar);
 const candidates=filteredCandidates();
 if(!candidates.length){root.append(el("div","empty",state.task.candidates.some(candidate=>candidate.active)?"该筛选条件下没有候选":"暂无候选"));return;}
 for(const candidate of candidates){
  const review=candidate.review?.status||"pending",card=el("div","candidate"+(candidate.id===state.selectedId?" selected":""));
  card.tabIndex=0;card.setAttribute("role","button");card.setAttribute("aria-pressed",String(candidate.id===state.selectedId));
  const row=el("div","cand-row"),id=el("span","cand-id",candidate.id),source=el("span","source"+(candidate.source==="manual"?" manual":""),candidate.source==="manual"?"人工":"算法");
  row.append(id,source);
  const polarity=({missing_copper:"missing",extra_copper:"extra",mixed:"mixed",unknown:"unknown"})[candidate.polarity]||"unknown";
  const description=el("div","cand-desc"),polarityDot=el("i","polarity-dot "+polarity),polarityText=document.createTextNode(POLARITY[candidate.polarity]||"未判定"),statusDot=el("i","review-dot "+review),statusText=el("span","review-status-text",REVIEW[review]||"待复核");
  description.append(polarityDot,polarityText,statusDot,statusText);
  if(candidate.score!=null)description.append(document.createTextNode(` · ${Number(candidate.score).toFixed(2)}`));
  if(review==="confirmed"&&candidate.review?.defect_type)description.append(document.createTextNode(` · ${DEFECT[candidate.review.defect_type]||candidate.review.defect_type}`));
  card.append(row,description);
  if(candidate.review?.note)card.append(el("div","cand-desc",candidate.review.note.split("\n")[0]));
  card.addEventListener("click",()=>onSelect(candidate.id));
  card.addEventListener("keydown",event=>{if(event.key==="Enter"||event.key===" "){event.preventDefault();onSelect(candidate.id);}});
  root.append(card);
 }
 root.querySelector(".candidate.selected")?.scrollIntoView({block:"nearest"});
}
