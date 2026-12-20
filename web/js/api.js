export class ApiError extends Error {
  constructor(code, message, details = {}, httpStatus = 0) { super(message); this.name = "ApiError"; this.code = code; this.details = details; this.httpStatus = httpStatus; }
}
export const ERROR_TEXT = {
  INVALID_REQUEST:"请求参数不正确", FILE_MISSING:"请同时选择模板图和待检图", UNSUPPORTED_FORMAT:"仅支持 PNG、JPG、BMP、TIF 图像", FILE_TOO_LARGE:"文件过大（单个文件不超过 20 MB）", IMAGE_DECODE_FAILED:"图像文件无法解码，请确认文件未损坏", IMAGE_TOO_SMALL:"图像尺寸过小", IMAGE_TOO_LARGE:"图像像素数过大", SIZE_MISMATCH:"模板图与待检图尺寸不一致", TASK_NOT_FOUND:"任务不存在或已被删除", CANDIDATE_NOT_FOUND:"候选不存在", IMAGE_NOT_FOUND:"图像不存在", SAMPLE_NOT_FOUND:"样例不存在", SAMPLE_INVALID:"样例信息不完整或不合法", SAMPLE_ALREADY_EXISTS:"这组模板图和待检图已经存在于内置样例中", REVIEW_INVALID:"复核内容不完整或不合法", BBOX_TOO_SMALL:"框选区域太小（每边至少 3 像素）", BBOX_OUT_OF_BOUNDS:"框选区域超出图像范围", CANNOT_DELETE_ALGORITHM_CANDIDATE:"算法候选不能删除，请改为驳回", CANDIDATE_INACTIVE:"该候选已归档", REVISION_CONFLICT:"任务已被其他窗口修改，已刷新到最新状态", CALIBRATION_INVALID:"校准提案无法应用", TASK_BUSY:"任务正忙，请稍后重试", INTERNAL_ERROR:"服务器内部错误", NETWORK_ERROR:"无法连接本地服务，请确认后端已启动（python app.py）。", NOT_FOUND:"接口不存在", INVALID_RESPONSE:"服务端返回了无法读取的数据"
};
async function request(path, options = {}) {
  let resp;
  try { resp = await fetch(path, options); } catch { throw new ApiError("NETWORK_ERROR", ERROR_TEXT.NETWORK_ERROR); }
  let payload = null;
  if (!resp.ok) {
    try { payload = await resp.json(); } catch {}
    const e = payload?.error;
    if (e) throw new ApiError(e.code, e.message || ERROR_TEXT[e.code] || "请求失败", e.details || {}, resp.status);
    throw new ApiError("HTTP_" + resp.status, "请求失败（HTTP " + resp.status + "）", {}, resp.status);
  }
  return resp;
}
async function jsonResponse(resp) { try { return await resp.json(); } catch { throw new ApiError("INVALID_RESPONSE",ERROR_TEXT.INVALID_RESPONSE,{},resp.status); } }
export async function apiGet(path) { return jsonResponse(await request(path)); }
export async function apiPost(path, body) { return jsonResponse(await request(path,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})); }
export async function apiPatch(path, body) { return jsonResponse(await request(path,{method:"PATCH",headers:{"Content-Type":"application/json"},body:JSON.stringify(body)})); }
export async function apiDelete(path) { return jsonResponse(await request(path,{method:"DELETE"})); }
export async function apiUploadTask(formData) { return jsonResponse(await request("/api/tasks",{method:"POST",body:formData})); }
export async function apiDownload(path) { const resp=await request(path); const cd=resp.headers.get("Content-Disposition")||""; let filename=cd.match(/filename\*?=(?:UTF-8''|\")?([^\";]+)/i)?.[1]; if(filename)try{filename=decodeURIComponent(filename.replace(/^"|"$/g,""));}catch{} return {blob:await resp.blob(),filename}; }
export function errorMessage(error) { if(error?.code)return error.message||ERROR_TEXT[error.code]||"请求失败"; return ERROR_TEXT["INVALID_RESPONSE"]; }
