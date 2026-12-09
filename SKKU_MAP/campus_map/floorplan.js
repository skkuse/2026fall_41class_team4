"use strict";

const FloorPlan = (() => {
  const ns = "http://www.w3.org/2000/svg";
  const verticalScale = 1013 / 1350;
  const colors = {entry: "#98541d", stairs: "#45556f"};
  const points = coordinates => coordinates.map(pair => pair.join(",")).join(" ");
  const svgElement = (name, attrs = {}, label) => {
    const node = document.createElementNS(ns, name);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, value);
    if (label) node.textContent = label;
    return node;
  };
  const polygon = (coordinates, fill, stroke, width, extra = {}) => svgElement("polygon", {
    points: points(coordinates), fill, stroke, "stroke-width": width, "stroke-linejoin": "round", ...extra
  });

  function bounds({crop, vector}) {
    const outlineX = vector.outline.map(([x]) => x);
    const outlineY = vector.outline.map(([, y]) => y);
    const left = Math.min(crop[0], ...outlineX) - 8;
    const top = Math.min(crop[1], ...outlineY) - 8;
    const right = Math.max(crop[2], ...outlineX) + 8;
    const bottom = Math.max(crop[3], ...outlineY) + 8;
    return [left, top * verticalScale, right - left, (bottom - top) * verticalScale];
  }

  function resolve(building, floor, photo, visitor = false) {
    const key = [building, floor, photo].join("/");
    const authored = window.campusPlans.layouts.find(item =>
      item.building === building && item.floor === floor && item.photo === photo);
    const trace = window.vectorTraces?.[photo];
    const features = window.roomEvidence?.[key] || [];
    const layout = authored || (trace ? {building, floor, photo, trace, features} : null);
    if (!layout) return null;
    const reviewed = window.reviewedFloorGeometry?.[photo];
    const reviewedFeatures = reviewed?.features[building] || [];
    const withAreas = [
      ...layout.features.filter(item => !reviewedFeatures.some(feature => feature.id === item.id)),
      ...reviewedFeatures,
    ];
    const legacyProjection = window.planProjection?.[authored ? key : photo];
    const verified = window.entranceEvidence?.[photo]?.[building];
    const annotated = withAreas.map(item => verified?.[item.id]
      ? {...item, entranceEvidence: verified[item.id]} : item);
    const schematic = visitor && window.visitorFloorPlans?.[key];
    const projection = window.planProjection?.[key] || window.planProjection?.[photo];
    if (!schematic || !projection) return {...layout, features: annotated, projection: legacyProjection, reviewed};

    const improvements = new Map(schematic.features.map(feature => [feature.id, feature]));
    const otherFeatures = annotated.filter(item => !improvements.has(item.id) && item.kind !== "corridor").map(item => ({
      ...item, point: schematicPoint(schematic, project(item.point, projection.matrix)),
      shape: item.kind === "room" ? null : item.shape?.map(pair => schematicPoint(schematic, project(pair, projection.matrix)))
    }));
    return {...layout, schematic, projection, features: [...schematic.features, ...otherFeatures]};
  }

  function size(layout) {
    if (layout.schematic) return layout.schematic.size;
    if (layout.projection) return layout.projection.size;
    return layout.trace ? layout.trace.size : bounds(layout).slice(2);
  }

  function project([x, y], matrix) {
    const [a, b, c, d, e, f, g, h, i] = matrix;
    const w = g * x + h * y + i;
    return [(a * x + b * y + c) / w, (d * x + e * y + f) / w];
  }

  function toFraction(layout, point) {
    if (layout.projection) {
      const [x, y] = project(point, layout.projection.matrix), [width, height] = size(layout);
      return [x / width, y / height];
    }
    const [left, top, width, height] = photoRegion(layout);
    return [(point[0] - left) / width, (point[1] - top) / height];
  }

  function fromFraction(layout, [x, y]) {
    if (layout.projection) {
      const [width, height] = size(layout);
      return project([x * width, y * height], layout.projection.inverse);
    }
    const [left, top, width, height] = photoRegion(layout);
    return [left + x * width, top + y * height];
  }

  function stage(layout, legacyView, legacyScale) {
    if (!layout.projection) return {view: legacyView, yScale: legacyScale, unit: 1, point: pair => pair};
    return {view: [0, 0, ...size(layout)], yScale: 1, unit: 1.5,
      point: pair => project(pair, layout.projection.matrix)};
  }

  function preference(item) {
    if (item.schematic) {
      return (item.schematic.outline.length ? -3 : -1) - Math.min(.95, item.schematic.features.length / 120);
    }
    if (item.vector) return 0;
    if (item.reviewed?.outline.length) return .25;
    return 1 + Number(item.trace.style === "directory") + Number(item.trace.limited) * 2 -
      Math.min(.9, item.features.length / 60);
  }

  function label(item, compact, yScale = verticalScale, unit = 1, fitWidth = Infinity) {
    const [x, y] = item.point;
    const fontSize = (compact ? 8.5 : 12) * unit;
    const fit = fitWidth < item.name.length * fontSize * .59
      ? {textLength: fitWidth, lengthAdjust: "spacingAndGlyphs"} : {};
    return svgElement("text", {x, y, fill: "#172c25",
      transform: `translate(0 ${y}) scale(1 ${1 / yScale}) translate(0 ${-y})`,
      "font-family": "system-ui, sans-serif", "font-size": fontSize, "font-weight": 700, ...fit,
      "data-font-size": fontSize, ...(Number.isFinite(fitWidth) ? {"data-label-width": fitWidth} : {}),
      stroke: "#fbfcfc", "stroke-width": 1.5 * unit, "stroke-linejoin": "round", "paint-order": "stroke",
      class: compact ? "room-number compact-number" : "room-number",
      "dominant-baseline": "central", "text-anchor": "middle", "pointer-events": "none"},
    item.name);
  }

  function roomStage(layout) {
    if (layout.schematic) return {view: [0, 0, ...(layout.schematic.view_size || size(layout))], yScale: 1, unit: 1.5, point: pair => pair};
    const [left, top, width, height] = photoRegion(layout);
    const [svgWidth, svgHeight] = size(layout);
    const legacyScale = svgHeight * width / (svgWidth * height);
    return stage(layout, [left, top * legacyScale, width, height * legacyScale], legacyScale);
  }

  function roomLayer(layout, title, select) {
    const {view, yScale, unit, point} = roomStage(layout);
    const svg = svgElement("svg", {class: "floor-drawing", viewBox: view.join(" "),
      "aria-label": title});
    const layer = svgElement("g", {transform: `scale(1 ${yScale})`});
    svg.append(layer);
    const clean = layout.schematic;
    if (clean) {
      for (const inset of clean.insets || []) {
        const [x, y] = inset.position;
        layer.append(svgElement("line", {x1:x, y1:y - 18, x2:view[2] - x, y2:y - 18,
          stroke:"#89978e", "stroke-dasharray":"7 5"}));
        layer.append(svgElement("text", {x, y, fill:"#43594f", "font-size":32, "font-weight":700},
          "추가 호실 · 본도면과 연결 위치 확인 필요"));
        for (const shape of inset.corridors) layer.append(polygon(shape, "#cfe6e6", "none", 0));
        for (const line of inset.exterior) layer.append(svgElement("polyline", {points:points(line),
          fill:"none", stroke:"#89978e", "stroke-width":1}));
      }
      for (const shape of clean.outline) layer.append(polygon(shape, "#f5f8f6", "none", 0));
      for (const shape of clean.corridors) layer.append(polygon(shape, "#cfe6e6", "none", 0));
      for (const line of clean.centerlines) layer.append(svgElement("polyline", {points: points(line), fill: "none",
        stroke: "#7ba3a4", "stroke-width": 2, "stroke-dasharray": "6 4"}));
    } else if (layout.reviewed?.outline.length) {
      const drawing = layout.reviewed;
      const path = (lines, close) => lines.map(line => "M" + line.map(point).map(pair => pair.join(" ")).join("L") + close).join("");
      layer.append(
        svgElement("path", {"data-layer": "spaces", d: path(drawing.outline, "Z"),
          fill: "#f8faf9", stroke: "#66756f", "stroke-width": 1.05 * unit}),
        svgElement("path", {"data-layer": "circulation", d: path(drawing.circulation, "Z"), fill: "#e5eee9"}),
        svgElement("path", {"data-layer": "walls", d: path(drawing.walls, ""),
          fill: "none", stroke: "#89978e", "stroke-width": .72 * unit})
      );
    }
    const occupied = [];
    const textBox = (x, y, halfWidth, height) =>
      [x - halfWidth, y * yScale - height, x + halfWidth, y * yScale + height];
    const features = [...layout.features].sort((a,b) => Number(a.kind !== "room") - Number(b.kind !== "room") ||
      Number(Boolean(b.shape)) - Number(Boolean(a.shape)));
    for (const item of features) {
      const group = selectable(item, select);
      const [x, y] = point(item.point);
      if (item.kind === "restroom") {
        drawRestroom(group, item, [x, y], unit);
      } else if (item.kind !== "room") {
        drawServiceArea(group, item, point, unit, yScale);
      } else if (item.shape) {
        const shape = item.shape.map(point), xs = shape.map(pair => pair[0]);
        const wall = clean || item.boundary_source === "reviewed_plan" ? "#89978e" : "none";
        group.append(polygon(shape, "#dbece2", wall, .72 * unit, {class: "room-area", "pointer-events": "fill", "fill-opacity": .48}));
        const width = Math.max(...xs) - Math.min(...xs);
        group.append(label({...item, point: [x, y]}, width < item.id.length * 6.2 * unit, yScale, unit, width * .91));
        occupied.push(textBox(x, y, Math.min(width * .47, item.name.length * 3.3 * unit), 6 * unit));
      } else {
        const half = item.name.length * 2.6 * unit + 1;
        const upper = [x, y - 9 * unit / yScale];
        const alternatives = [[x, y], upper, [x, y + 9 * unit / yScale],
          [x + half + 6 * unit, y], [x - half - 6 * unit, y]];
        const position = alternatives.find(([lx, ly]) => {
          const [left, top, right, bottom] = textBox(lx, ly, half, 5 * unit);
          return left >= view[0] && right <= view[0] + view[2] && top >= view[1] && bottom <= view[1] + view[3]
            && !occupied.some(([a,b,c,d]) => left < c && right > a && top < d && bottom > b);
        }) || upper;
        occupied.push(textBox(...position, half, 5 * unit));
        group.append(svgElement("rect", {x: position[0] - half, y: position[1] - 5 * unit / yScale,
          width: half * 2, height: 10 * unit / yScale, fill: "transparent"}));
        group.classList.add("room-label-only");
        group.append(label({...item, point: position}, false, yScale, .78 * unit));
      }
      layer.append(group);
    }
    if (clean) {
      const wall = {"data-layer": "exterior", fill: "none", stroke: "#43594f",
        "stroke-width": 2.2, "stroke-linejoin": "round", "pointer-events": "none"};
      for (const shape of clean.outline) layer.append(svgElement("polygon", {points: points(shape), ...wall}));
      for (const line of clean.exterior) layer.append(svgElement("polyline", {points: points(line), ...wall}));
    }
    return svg;
  }

  function selectable(item, select) {
    const group = svgElement("g", {"data-feature": item.id, "data-kind": item.kind, tabindex: 0,
      role: "button", "aria-pressed": "false", "aria-label": item.name + (item.kind === "room" ? " 호실" : "")});
    group.append(svgElement("title", {}, item.entranceEvidence ? `${item.name} · ${item.entranceEvidence} 확인` : item.name));
    group.onclick = () => select(item);
    group.onkeydown = event => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        select(item);
      }
    };
    return group;
  }

  function drawServiceArea(group, item, point, unit, yScale) {
    const [x, y] = point(item.point);
    const style = {class: "room-area", "pointer-events": "fill"};
    const shape = item.shape?.map(point);
    if (shape) group.append(polygon(shape, "#e4ebe7", "#84958d", .72 * unit, style));
    else group.append(svgElement("ellipse", {cx: x, cy: y, rx: 9 * unit, ry: 9 * unit / yScale,
      fill: "transparent", ...style}));
    const xs = shape?.map(([sx]) => sx);
    const scale = xs ? Math.min(unit, (Math.max(...xs) - Math.min(...xs)) / 14) : unit;
    const icon = svgElement("g", {
      transform: `translate(${x},${y}) scale(${scale} ${scale / yScale})`, "pointer-events": "none"
    });
    icon.append(svgElement("path", {
      d: item.kind === "stairs" ? "M-5 4h3V1h3v-3h4" : "M0-5h5V5H0M-5 0h7M0-2l2 2-2 2",
      fill: "none", stroke: colors[item.kind], "stroke-width": 1.3, "stroke-linecap": "round", "stroke-linejoin": "round"
    }));
    group.append(icon);
  }

  function drawRestroom(group, item, [x, y], unit) {
    const style = {class: "room-area", "pointer-events": "fill"};
    if (item.shape) group.append(polygon(item.shape, "#c7dff0", "#6388a2", unit, style));
    else group.append(svgElement("circle", {cx: x, cy: y, r: 6 * unit, fill: "#c7dff0",
      stroke: "#38698b", "stroke-width": unit, ...style}));
    const xs = item.shape?.map(([sx]) => sx);
    const width = xs ? Math.max(...xs) - Math.min(...xs) : 28 * unit;
    group.append(svgElement("text", {x, y: item.shape ? y : y - 11 * unit, fill: "#214b69",
      "font-size": Math.min(10 * unit, width / 3.5), "font-weight": 700,
      "dominant-baseline": "central", "text-anchor": "middle", "pointer-events": "none"}, "화장실"));
  }

  function draw(layout, title, select) {
    const {view, yScale, unit, point} = stage(layout, bounds(layout), verticalScale);
    const svg = svgElement("svg", {class: "floor-drawing", viewBox: view.join(" "), "aria-label": title});
    svg.append(svgElement("title", {}, title), svgElement("rect", {
      x: view[0], y: view[1], width: view[2], height: view[3], fill: "#fbfcfc"
    }));
    const layer = svgElement("g", {transform: `scale(1 ${yScale})`});
    svg.append(layer);
    const {outline, rooms, voids, details} = layout.vector;
    layer.append(polygon(outline.map(point), "#e9efeb", "#66756f", 1.05 * unit));
    for (const shape of details) layer.append(polygon(shape.map(point), "#e0e7e2", "none", 0));
    for (const shape of voids) layer.append(polygon(shape.map(point), "#fbfcfc", "#b5c0b9", .6 * unit));

    for (const item of layout.features) {
      const {id, kind, name} = item;
      if (kind === "corridor") continue;
      const group = selectable(item, select);
      if (kind === "room") {
        const shape = rooms[id].map(point);
        group.append(polygon(shape, "#fafbf9", "#89978e", .65 * unit, {class: "room-area", "pointer-events": "fill"}));
        const xs = shape.map(([x]) => x);
        const width = Math.max(...xs) - Math.min(...xs);
        group.append(label({...item, point: point(item.point)}, width < name.length * 6.2 * unit, yScale, unit, width * .91));
      } else {
        drawServiceArea(group, item, point, unit, yScale);
      }
      layer.append(group);
    }
    return svg;
  }

  function photoRegion(layout) {
    if (layout.trace) return layout.trace.region;
    const [x, y, width, height] = bounds(layout);
    return [x, y / verticalScale, width, height / verticalScale];
  }

  function placePhoto(image, frame, layout, plan, label) {
    const [left, top, width, height] = photoRegion(layout);
    const [w, h] = size(layout);
    frame.style.aspectRatio = w + "/" + h;
    if (layout.projection) {
      image.style.width = image.style.height = "100%";
      image.style.left = image.style.top = "0";
      image.alt = label;
      image.src = layout.projection.photo;
      return;
    }
    image.style.width = 100000 / width + "%";
    image.style.height = 100000 / height + "%";
    image.style.left = -left * 100 / width + "%";
    image.style.top = -top * 100 / height + "%";
    image.alt = label;
    image.src = plan.src;
  }

  function sourceLink(plan) {
    return plan.publicSize || location.protocol === "file:" ? plan.original : plan.src;
  }

  function exportSvg(layout, title) {
    const svg = drawVector(layout, title, () => {});
    const [width, height] = size(layout);
    svg.setAttribute("width", Math.round(width * 1.6));
    svg.setAttribute("height", Math.round(height * 1.6));
    for (const item of svg.querySelectorAll("[tabindex]")) {
      for (const attribute of ["tabindex", "role", "aria-pressed"]) item.removeAttribute(attribute);
    }
    return new XMLSerializer().serializeToString(svg);
  }

  function drawVector(layout, title, select) {
    if (layout.schematic) return roomLayer(layout, title, select);
    if (layout.vector) return draw(layout, title, select);
    const structure = window.vectorFloorStructures?.[layout.photo];
    if (!structure) return null;
    const [width, height] = size(layout);
    const base = svgElement("svg", {class: "floor-drawing", viewBox: `0 0 ${width} ${height}`, "aria-label": title});
    base.append(svgElement("title", {}, title), svgElement("rect", {width, height, fill: "#fbfcfc"}));
    const spaces = svgElement("g", {"data-layer": "spaces", fill: "#edf2f0", "aria-hidden": "true"});
    for (const shape of structure.spaces) spaces.append(svgElement("polygon", {points: points(shape)}));
    if (!layout.reviewed?.outline.length) base.append(spaces, svgElement("path", {"data-layer": "circulation", d: structure.circulation, fill: "#e3ede7",
      "fill-rule": "evenodd"}), svgElement("path", {"data-layer": "walls", d: structure.walls, fill: "none",
      stroke: "#66756f", "stroke-width": 1.25, "stroke-linecap": "round", "stroke-linejoin": "round"}));
    const labels = roomLayer(layout, title, select);
    labels.setAttribute("width", width);
    labels.setAttribute("height", height);
    labels.setAttribute("data-layer", "rooms");
    base.append(labels);
    return base;
  }

  function download(layout, name, title) {
    const source = exportSvg(layout, title);
    const link = document.createElement("a");
    link.download = name + ".svg";
    const url = URL.createObjectURL(new Blob([source], {type: "image/svg+xml;charset=utf-8"}));
    link.href = url;
    link.click();
    window.setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function fitRoomLabels(drawing) {
    for (const text of drawing.querySelectorAll("[data-label-width]")) {
      const matrix = text.getScreenCTM();
      if (!matrix) continue;
      const scale = Math.hypot(matrix.c, matrix.d);
      if (!scale) continue;
      const width = Number(text.dataset.labelWidth);
      text.toggleAttribute("data-label-too-small", width * Math.hypot(matrix.a, matrix.b) < text.textContent.length * 4);
      const size = Math.max(Number(text.dataset.fontSize),
        Math.min(11 / scale, width / (text.textContent.length * .50)));
      text.setAttribute("font-size", size);
      if (size * text.textContent.length * .59 > width) {
        text.setAttribute("textLength", width);
        text.setAttribute("lengthAdjust", "spacingAndGlyphs");
      } else {
        text.removeAttribute("textLength");
        text.removeAttribute("lengthAdjust");
      }
    }
  }

  function showRoute(drawing, layout, segments) {
    drawing.querySelector(".floor-route")?.remove();
    const matching = segments.filter(segment => segment.photo === layout.photo && segment.floor === layout.floor);
    if (!matching.length) return;
    const [width,height] = size(layout);
    const layer = svgElement("g", {class:"floor-route", "pointer-events":"none", "aria-label":"실내 안내 구간"});
    for (const segment of matching) {
      const coordinates = segment.points.map(value => {
        if (layout.schematic) return schematicPoint(layout.schematic, project(value, layout.projection.matrix));
        const [x,y] = toFraction(layout, value);
        return [x * width,y * height];
      });
      layer.append(svgElement("polyline", {points:points(coordinates), fill:"none", stroke:"#075dad",
        "stroke-width":4, "stroke-linecap":"round", "vector-effect":"non-scaling-stroke"}));
    }
    drawing.append(layer);
  }

  return {download, draw, drawVector, fitRoomLabels, fromFraction, placePhoto, preference, resolve, roomLayer, showRoute, size, sourceLink, toFraction};
})();
