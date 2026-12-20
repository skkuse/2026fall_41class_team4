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
assert.equal(all.features.filter(f=>f.kind==="room").length,170);
console.log({total,registered,drawingOnly:total-registered});
