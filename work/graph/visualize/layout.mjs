import {readFileSync} from 'node:fs';
// d3-force는 vendor 폴더에 들어 있어 npm install이 필요 없다.
const vendored=()=>new Function(readFileSync(new URL('./vendor/d3-force.js',import.meta.url),'utf8')+';return d3')();
const d3 = process.env.LOCAL_FORCE_MODULE
  ? (await import(process.env.LOCAL_FORCE_MODULE)).default : vendored();
const [rows,edges]=JSON.parse(readFileSync(0,'utf8'));
const sectors=[...new Set(rows.map(n=>n[2]))];
const degree=new Uint32Array(rows.length);
for(const [a,b] of edges){degree[a]++;degree[b]++}
const nodes=rows.map((n,i)=>{
  const a=sectors.indexOf(n[2])*2*Math.PI/sectors.length;
  const r=Math.sqrt(i)*10, b=i*2.399963;
  return {x:1300*Math.cos(a)+r*Math.cos(b),y:1300*Math.sin(a)+r*Math.sin(b)};
});
const links=edges.map(([source,target])=>({source,target}));
const sim=d3.forceSimulation(nodes).stop()
  .force('charge',d3.forceManyBody().strength(-38).theta(1.1))
  .force('link',d3.forceLink(links).distance(45).iterations(1))
  .force('gravity',d3.forceRadial(0).strength(.016))
  .alphaDecay(.038);
for(let i=0;i<142;i++) sim.tick();
// 전체 구조가 잡힌 뒤 겹친 노드만 살짝 떼어 놓는다.
const spread=d3.forceSimulation(nodes).stop().alphaDecay(0)
  .force('collide',d3.forceCollide((_,i)=>7+Math.min(16,Math.sqrt(degree[i])*.55)).strength(.8));
for(let i=0;i<30;i++) spread.tick();
console.log(JSON.stringify(nodes.map(n=>[Math.round(n.x*10)/10,Math.round(n.y*10)/10])));
