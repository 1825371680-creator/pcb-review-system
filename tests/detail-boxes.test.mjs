import assert from "node:assert/strict";
import test from "node:test";
import {classifyRows,groupDetailBoxes} from "../web/js/detail-boxes.js";

const width=40, height=20, identity=[[1,0,0],[0,1,0]];
function image(value){
  const rgba=new Uint8ClampedArray(width*height*4);
  for(let p=0;p<rgba.length;p+=4)rgba.set([value,value,value,255],p);
  return rgba;
}

test("自比为零；严格大于 40 且铜区归属翻转才保留",()=>{
  const reference=image(100),aligned=image(100),changes=new Uint8Array(width*height);
  classifyRows(changes,width,height,0,reference,aligned,identity,128,false);
  assert.deepEqual(groupDetailBoxes(changes,width,height,[]),[]);
  aligned[4]=140;aligned[8]=141;aligned[12]=20;
  classifyRows(changes,width,height,0,reference,aligned,identity,128,false);
  assert.deepEqual([...changes.slice(0,4)],[0,0,1,0]);
  assert.deepEqual(groupDetailBoxes(changes,width,height,[]),[]);
});

test("方向分组，3 个连续像素入框，邻近同向区域合并且保留证据边距",()=>{
  const changes=new Uint8Array(width*height);
  for(const x of [1,2,3,7,8,9])changes[3*width+x]=1;
  for(const x of [2,3,4])changes[4*width+x]=2;
  changes[3*width+20]=1;changes[3*width+21]=1;
  const [missing,extra]=groupDetailBoxes(changes,width,height,[]);
  assert.deepEqual(missing,{x1:0,y1:1,x2:12,y2:6,direction:1,area:6});
  assert.deepEqual(extra,{x1:0,y1:2,x2:7,y2:7,direction:2,area:3});
  // 只碰到留白时保留；同一证据落入已有复核框时去重。
  assert.equal(groupDetailBoxes(changes,width,height,[{x1:0,y1:1,x2:1,y2:3}]).length,2);
  assert.deepEqual(groupDetailBoxes(changes,width,height,[{x1:7,y1:3,x2:8,y2:4}]),[extra]);
});

test("图外填充被排除；分块行号和亮铜极性正确",()=>{
  const mask=new Uint8Array(width*height);
  const reference=image(220).slice(0,width*4),aligned=image(5).slice(0,width*4);
  classifyRows(mask,width,height,4,reference,aligned,[[1,0,2],[0,1,0]],128,true);
  assert.equal(mask[3*width+10],0);
  assert.deepEqual([...mask.slice(4*width,4*width+4)],[0,0,1,1]);
});
