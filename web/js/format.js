export const POLARITY={missing_copper:"缺铜",extra_copper:"多余铜",mixed:"混合",unknown:"未判定"};
export const DEFECT={open:"断路",short:"短路",mousebite:"鼠咬",spur:"毛刺",copper:"余铜",pin_hole:"针孔",other:"其他"};
export const REVIEW={pending:"待复核",confirmed:"已确认",rejected:"已驳回"};
export function el(tag,cls,text){const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;}
export function fmt(n,d=2){return n==null?"—":Number(n).toFixed(d)}
export function localTime(iso){try{return new Date(iso).toLocaleString("zh-CN")}catch{return ""}}
