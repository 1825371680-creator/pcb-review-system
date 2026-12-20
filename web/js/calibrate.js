import {state} from "./state.js";
import {el} from "./format.js";

export function renderCalibration(root,handlers){
 root.replaceChildren();
 if(!["ok","no_candidate"].includes(state.task.status)||state.calibration.disabled)return;

 const section=el("details","calibration");
 section.open=state.calibration.expanded===true;
 section.addEventListener("toggle",()=>{state.calibration.expanded=section.open;});
 const summary=el("summary","calibration-summary");
 summary.append(el("b","","阈值校准（实验）"),el("span","calibration-summary-hint","按复核结果尝试调整检测参数"));
 section.append(summary);

 const content=el("div","calibration-content");
 const counts=state.task.counts||{};
 content.append(el("div","subtle",`已确认 ${counts.confirmed??0} · 已驳回 ${counts.rejected??0} · 待复核 ${counts.pending??0}`));
 content.append(el("p","","系统根据你的确认/驳回结果，判断能否通过提高阈值或最小面积来减少误报。"));
 const button=el("button","btn secondary",state.calibration.busy?"正在分析…":"生成校准提案");
 button.disabled=state.calibration.busy;
 button.addEventListener("click",handlers.propose);
 content.append(button);
 if(state.calibration.error)content.append(el("div","error-box",state.calibration.error));
 const p=state.calibration.proposal;
 if(p){
  const box=el("div","proposal");
  box.append(el("b","",({ok:"可以调整",partial:"部分调整",insufficient_feedback:"反馈不足",no_safe_change:"无法安全调整"})[p.status]||p.status),el("div","",p.message||""));
  for(const [key,name] of [["diff_threshold","差异阈值"],["min_area_px","最小面积（像素）"]]){const change=p.changes?.[key];if(change)box.append(el("div","",`${name} ${change.from} → ${change.to}`));}
  const effect=p.predicted_effect||p;
  if(effect.removed)box.append(el("div","",`预计不再出现：${effect.removed.join("、")||"无"}`));
  const kept=effect.kept_confirmed;
  if(kept!=null)box.append(el("div","",`已确认候选保留：${Array.isArray(kept)?kept.length:kept}/${p.rationale?.n_confirmed??"—"}`));
  if(effect.at_risk?.length)box.append(el("div","proposal-risk",`可能被误删：${effect.at_risk.join("、")}`));
  if(["ok","partial"].includes(p.status)){const apply=el("button","btn primary",state.calibration.busy?"正在复筛…":"应用并复筛");apply.disabled=state.calibration.busy;apply.addEventListener("click",handlers.rescreen);box.append(apply);}
  content.append(box);
 }
 if(counts.inactive>0)content.append(el("div","archive-note",`已归档 ${counts.inactive} 个旧候选（复核记录保留在任务文件中）`));
 section.append(content);
 root.append(section);
}
