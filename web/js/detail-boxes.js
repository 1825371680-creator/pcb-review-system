// 每个位置保存一个方向：0 无变化，1 缺铜，2 多余铜。
export function classifyRows(mask, width, height, firstRow, template, aligned, matrix, copperThreshold, brightCopper) {
  const [[a,b,tx],[c,d,ty]]=matrix;
  const det=a*d-b*c;
  if (!Number.isFinite(det) || Math.abs(det)<1e-10) throw new Error("配准变换不可用");
  for (let i=0; i<template.length; i+=4) {
    const index=firstRow*width+i/4;
    const dx=index%width-tx, dy=Math.floor(index/width)-ty;
    const sx=(d*dx-b*dy)/det, sy=(a*dy-c*dx)/det;
    if (sx<0 || sy<0 || sx>width-1 || sy>height-1) continue;
    const gray=Math.round(.299*template[i]+.587*template[i+1]+.114*template[i+2]);
    const test=aligned[i];
    if (Math.abs(test-gray)<=40 || (gray<copperThreshold)===(test<copperThreshold)) continue;
    mask[index]=((gray<copperThreshold)!==brightCopper)?1:2;
  }
}

// 8 邻域。队列在各连通区之间复用，不递归，适用于细长线路。
function visitComponents(mask, width, height, queue, visit) {
  for (let seed=0; seed<mask.length; seed++) {
    if (!mask[seed]) continue;
    let tail=1;
    queue[0]=seed;
    mask[seed]=0;
    for (let head=0; head<tail; head++) {
      const p=queue[head], x=p%width, y=Math.floor(p/width);
      const left=Math.max(0,x-1), right=Math.min(width-1,x+1);
      for (let row=Math.max(0,y-1); row<=Math.min(height-1,y+1); row++) {
        for (let n=row*width+left; n<=row*width+right; n++) {
          if (mask[n]) { mask[n]=0; queue[tail++]=n; }
        }
      }
    }
    visit(tail);
  }
}

export function groupDetailBoxes(changes, width, height, reviewBoxes) {
  const boxes=[];
  if (!changes.some(Boolean)) return boxes;
  const covered=new Uint8Array(changes.length);
  for (const {x1,y1,x2,y2} of reviewBoxes) {
    const left=Math.max(0,Math.floor(x1)), right=Math.min(width,Math.ceil(x2));
    for (let y=Math.max(0,Math.floor(y1)); y<Math.min(height,Math.ceil(y2)); y++)
      covered.fill(1,y*width+left,y*width+right);
  }
  const work=new Uint8Array(changes.length), evidence=new Uint8Array(changes.length);
  const queue=new Uint32Array(changes.length);
  for (const direction of [1,2]) {
    evidence.fill(0);
    for (let i=0; i<changes.length; i++) work[i]=Number(changes[i]===direction);
    visitComponents(work,width,height,queue,count=>{
      if (count>=3) for (let i=0; i<count; i++) evidence[queue[i]]=1;
    });
    // 扩展两像素只决定邻近同向区域是否合组。后面用原始证据求面积与边界。
    for (let y=0; y<height; y++) {
      for (let x=0; x<width; x++) {
        if (!evidence[y*width+x]) continue;
        const start=x;
        while (x+1<width && evidence[y*width+x+1]) x++;
        const left=Math.max(0,start-2), right=Math.min(width,x+3);
        for (let row=Math.max(0,y-2); row<=Math.min(height-1,y+2); row++)
          work.fill(1,row*width+left,row*width+right);
      }
    }
    visitComponents(work,width,height,queue,count=>{
      let left=width, top=height, right=0, bottom=0, area=0;
      for (let i=0; i<count; i++) {
        const p=queue[i];
        if (!evidence[p]) continue;
        if (covered[p]) return;
        const x=p%width, y=Math.floor(p/width);
        left=Math.min(left,x); top=Math.min(top,y);
        right=Math.max(right,x+1); bottom=Math.max(bottom,y+1); area++;
      }
      boxes.push({x1:Math.max(0,left-2),y1:Math.max(0,top-2),
                  x2:Math.min(width,right+2),y2:Math.min(height,bottom+2),direction,area});
    });
  }
  return boxes;
}
