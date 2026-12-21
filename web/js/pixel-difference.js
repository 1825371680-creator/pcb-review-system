// 两个画布共用当前图层。缩放、平移和修改透明度不会重复请求原分辨率差异图。
let current = null;

export function clearPixelDifference() {
  current?.controller.abort();
  current?.image?.close();
  current = null;
}

export function pixelDifference(task, images, threshold, onReady) {
  const params = new URLSearchParams({min_delta: threshold, expected_round: task.detection.round});
  const url = `/api/tasks/${encodeURIComponent(task.task_id)}/comparison/difference.png?${params}`;
  if (current?.url === url) return current;
  clearPixelDifference();
  const layer = {url, controller: new AbortController(), image: null, message: "正在计算像素差异…"};
  current = layer;
  load(layer, onReady, images, task, threshold);
  return layer;
}

async function compareInBrowser(images, task, threshold, signal) {
  const {width,height}=task.images.template;
  const tile=document.createElement("canvas");
  tile.width=width;tile.height=Math.min(96,height);
  const ctx=tile.getContext("2d",{willReadFrequently:true});
  const result=document.createElement("canvas");
  result.width=width;result.height=height;
  const out=result.getContext("2d");
  const [[a,b,tx],[c,d,ty]]=task.registration.matrix;
  const det=a*d-b*c;
  let changed=0,compared=0;
  for(let y=0;y<height;y+=tile.height){
    signal.throwIfAborted();
    const rows=Math.min(tile.height,height-y);
    ctx.drawImage(images.template,0,y,width,rows,0,0,width,rows);
    const source=ctx.getImageData(0,0,width,rows).data;
    ctx.drawImage(images.aligned,0,y,width,rows,0,0,width,rows);
    const pixels=ctx.getImageData(0,0,width,rows),data=pixels.data;
    for(let row=0;row<rows;row++){
      const dy=y+row-ty;
      for(let x=0;x<width;x++){
        const i=(row*width+x)*4,dx=x-tx;
        const sx=(d*dx-b*dy)/det, sy=(a*dy-c*dx)/det;
        const aligned=data[i];
        data[i+3]=0;
        if(sx<0||sy<0||sx>width-1||sy>height-1)continue;
        compared++;
        const gray=Math.round(.299*source[i]+.587*source[i+1]+.114*source[i+2]);
        const delta=aligned-gray;
        if(Math.abs(delta)<threshold)continue;
        changed++;
        data[i]=delta>0?255:22;data[i+1]=delta>0?77:119;data[i+2]=delta>0?79:255;data[i+3]=255;
      }
    }
    out.putImageData(pixels,0,y);
    if(y+rows<height)await new Promise(resolve=>setTimeout(resolve,0));
  }
  return {image:await createImageBitmap(result),changed,compared};
}

async function load(layer, onReady, images, task, threshold) {
  try {
    if(images.browserComparison){
      const {image,changed,compared}=await compareInBrowser(images,task,threshold,layer.controller.signal);
      if(current!==layer){image.close();return;}
      layer.image=image;
      layer.message=`变化 ${changed.toLocaleString()} / 重叠 ${compared.toLocaleString()} 像素（浏览器解码）`;
      onReady();return;
    }
    const response = await fetch(layer.url, {signal: layer.controller.signal});
    if (!response.ok) {
      const data = await response.json();
      throw new Error(data.error?.message || "无法载入差异图");
    }
    const image = await createImageBitmap(await response.blob());
    if (current !== layer) { image.close(); return; }
    layer.image = image;
    const changed = Number(response.headers.get("X-Changed-Pixels"));
    const compared = Number(response.headers.get("X-Compared-Pixels"));
    layer.message = `变化 ${changed.toLocaleString()} / 重叠 ${compared.toLocaleString()} 像素`;
  } catch (error) {
    if (current !== layer || layer.controller.signal.aborted) return;
    layer.message = error.message || "无法载入差异图";
    layer.failed = true;
  }
  onReady();
}
