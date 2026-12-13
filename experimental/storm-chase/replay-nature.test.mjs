import test from 'node:test';
import assert from 'node:assert/strict';
import {radarEchoes,cellNature,radarTracks} from './replay-chase.mjs';

const palette={35:[246,211,45,235],45:[246,126,37,240],55:[215,43,47,250],65:[177,55,203,255]};
function scene(...rectangles){
 const pixels=new Uint8ClampedArray(644*650*4);
 for(const [x,y,width,height,level] of rectangles){
  for(let i=x;i<x+width;i++)for(let j=y;j<y+height;j++)
   pixels.set(palette[level],((j*4+2)*644+i*4+2)*4);
 }
 return radarEchoes(pixels,644,650);
}
function classify(now,mid=now,old=mid){
 const frames=[old,mid,now].map((echoes,i)=>({t:i*300000,echoes}));
 return cellNature(frames,radarTracks(frames)[0]);
}
test('suivi réciproque de trois images, un seul noyau compact',()=>{
 const cell=x=>scene([x,70,4,4,55]);
 assert.equal(classify(cell(73),cell(71),cell(69)).kind,'mono');
 assert.equal(classify(cell(70),cell(70),scene([70,70,4,4,35])).kind,'unknown');
});
test('deux noyaux proches sans enveloppe commune restent indéterminés',()=>{
 const cells=[[50,50,4,4,55],[60,50,4,4,55]];
 assert.equal(classify(scene(...cells)).kind,'unknown');
 const grouped=scene([50,51,14,1,35],...cells);
 assert.equal(classify(grouped).kind,'multi');
 assert.equal(classify(grouped,grouped,scene(...cells)).kind,'unknown');
});
test('plusieurs maxima dans un même écho fort et rejet des pixels isolés',()=>{
 const base=[[55,71,12,4,45],[55,71,3,2,55]];
 const merged=scene(...base,[64,71,3,2,65]);
 assert.equal(merged.length,1);
 assert.equal(classify(merged).kind,'multi');
 assert.equal(classify(scene(...base,[64,71,1,1,65])).kind,'mono');
 assert.equal(classify(scene(...base,[59,71,2,2,65])).kind,'mono');
});
test('ligne uniquement avec plusieurs noyaux étendus et alignés',()=>{
 const row=[30,42,54,66].map(x=>[x,50,3,3,55]);
 const line=scene([30,51,39,1,35],...row);
 assert.equal(classify(line).kind,'line');
 assert.equal(classify(scene([30,51,39,2,55])).kind,'unknown');
 const group=scene([30,50,15,15,35],...[30,42].flatMap(x=>[50,62].map(y=>[x,y,3,3,55])));
 assert.equal(classify(group).kind,'multi');
});
test('écho modéré, bord, très grande surface et suivi trop court',()=>{
 for(const r of [[65,75,5,5,35],[0,20,5,5,55],[60,60,15,15,65]])assert.equal(classify(scene(r)).kind,'unknown');
 const echoes=scene([65,75,4,4,65]);
 for(const times of [[0],[0,300000],[0,300000,900000]])
  assert.equal(cellNature(times.map(t=>({t,echoes})),echoes[0]).kind,'unknown');
});
test('association ambiguë et forte réflectivité ne permettent pas de conclure à une rotation',()=>{
 const e=scene([51,50,3,3,65]),split=scene([48,50,3,3,65],[54,50,3,3,65]);
 assert.equal(classify(e,split,e).kind,'unknown');
 assert.equal(classify(e).kind,'mono');
 assert.doesNotMatch(classify(e).label,/supercell/i);
});
