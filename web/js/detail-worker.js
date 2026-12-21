import {classifyRows,groupDetailBoxes} from "./detail-boxes.js";

self.onmessage=({data})=>{
  const {template,aligned,matrix,copperThreshold,brightCopper,reviewBoxes}=data;
  try {
    const {width,height}=template;
    if (width!==aligned.width || height!==aligned.height) throw new Error("图像尺寸不一致");
    const tile=new OffscreenCanvas(width,Math.min(96,height));
    const ctx=tile.getContext("2d",{willReadFrequently:true});
    const changes=new Uint8Array(width*height);
    for (let y=0; y<height; y+=tile.height) {
      const rows=Math.min(tile.height,height-y);
      ctx.drawImage(template,0,y,width,rows,0,0,width,rows);
      const reference=ctx.getImageData(0,0,width,rows).data;
      ctx.drawImage(aligned,0,y,width,rows,0,0,width,rows);
      const test=ctx.getImageData(0,0,width,rows).data;
      classifyRows(changes,width,height,y,reference,test,matrix,copperThreshold,brightCopper);
    }
    self.postMessage({boxes:groupDetailBoxes(changes,width,height,reviewBoxes)});
  } catch (error) {
    self.postMessage({error:error.message});
  } finally {
    template.close();aligned.close();
  }
};
