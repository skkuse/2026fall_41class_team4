// Run with node test_linked.cjs. Uses only the map's own published files.
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");
const assert = require("node:assert/strict");
const context = vm.createContext({window:{}});
for (const name of ["catalogue","traces","trace-source","rectification","room-evidence",
  "entrance-evidence","schematic-coordinates","visitor-floor-plans","floorplan","discovery-data"]) {
  vm.runInContext(fs.readFileSync(path.join(__dirname,"../campus_map",name+".js"),"utf8"),context);
}
const plan = vm.runInContext("FloorPlan",context);
const {campusPlans,campusDiscovery} = context.window;
const families = [[48,18,19],[20,21,22]];
const panels = [];
let total=0, registered=0;
for (const ids of families) {
  for (let n=1;n<=5;n++) {
    const floor=n+"F";
    const parts=ids.map(id=>campusPlans.buildings.find(b=>b.id===id).floors[floor].plans
      .map(photo=>plan.resolve(id,floor,photo,true)).find(w=>w?.schematic));
    if (ids[0]===20) {
      for (const [index,w] of parts.entries()) {
        const {number,frame,outline,partitions,bounds}=w.schematic;
        assert.equal(number,String(25+index));
        assert.equal(outline.length,1);
        assert.equal(partitions.length,0);
        assert(index===1 ? frame.height>3*frame.width : frame.width>1.8*frame.height);
        const [left,top,right,bottom]=bounds;
        for (const f of w.features) {
          const [x,y]=f.point;
          assert(x>=left && x<=right && y>=top && y<=bottom);
        }
        assert.equal(w.features.filter(f=>f.kind==="room").length,
          w.full.features.filter(f=>f.kind==="room").length);
      }
    }
    const linked=plan.linked(parts);
    assert(linked);
    const rooms=linked.features.filter(f=>f.kind==="room");
    const expected=parts.flatMap(w=>w.features.filter(f=>f.kind==="room"));
    assert.equal(rooms.length,expected.length);
    assert.equal(new Set(rooms.map(r=>r.id)).size,rooms.length);
    for (const f of rooms) {
      const b=campusPlans.buildings.find(b=>b.id===f.owner);
      assert.equal(f.level,floor);
      assert(f.id.startsWith(b.number),f.id);
      assert(campusDiscovery.route_buildings.includes(f.owner));
      assert(f.point.every((v,i)=>v>=0 && v<=linked.schematic.size[i]));
      if (campusDiscovery.facilities.some(t=>t.building===b.id && t.room===f.id && t.floor===floor)) registered++;
      total++;
    }
    if (ids[0]===48?n===3:n===2) panels.push(linked);
    assert.equal(plan.linked([parts[0],null,parts[2]]),null);
  }
}
const all=plan.bridge(panels.reverse());
assert.equal(all.features.filter(f=>f.kind==="room").length,169); // 21314 is represented by the two directory rooms only.
assert(!all.features.some(f=>f.id==="21314"));
for(const room of ["21314A","21314B"]) assert(all.features.some(f=>f.id===room));
console.log({total,registered,drawingOnly:total-registered});
