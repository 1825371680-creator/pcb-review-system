export const state={view:"home",home:{samples:[],samplesError:null,recentTasks:[],creating:false,createError:null},task:null,loadingTask:false,taskError:null,selectedId:null,filter:"all",viewport:{scale:1,tx:0,ty:0,fitted:true},overlay:{mode:"detail",opacity:.60,minDelta:1,showBoxes:false},manual:{active:false,draft:null,formOpen:false},form:{status:"pending",defect_type:"",note:"",reviewer:""},formDirty:false,saving:false,banner:null,calibration:{busy:false,proposal:null,error:null},images:{template:null,aligned:null,missing:null,extra:null},canvasError:null};
let renderCallback=()=>{};
export function bindRenderer(callback){renderCallback=typeof callback==="function"?callback:()=>{};}
export function setState(patch){Object.assign(state,patch);renderCallback();}
