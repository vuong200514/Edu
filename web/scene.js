(() => {
  "use strict";
  /* Backgrounds behind the chat: painted sky and schoolyard. */
  const skies = [
    { id: "day", name: "Ban ngày", light: true },
    { id: "night", name: "Ban đêm", light: false },
  ];
  const vertex = `attribute vec2 a; void main() { gl_Position = vec4(a, 0., 1.); }`;
  // One sky per scene. The weights cross-fade when the scene changes.
  const fragment = `
precision highp float;
uniform vec2 size;
uniform float time;
uniform vec2 mixing;
uniform vec2 look;

float hash(vec2 p) {
  p = fract(p * vec2(123.34, 456.21));
  p += dot(p, p + 45.32);
  return fract(p.x * p.y);
}
float noise(vec2 p) {
  vec2 i = floor(p), f = fract(p);
  f = f * f * (3. - 2. * f);
  return mix(mix(hash(i), hash(i + vec2(1, 0)), f.x),
             mix(hash(i + vec2(0, 1)), hash(i + vec2(1, 1)), f.x), f.y);
}
float fbm(vec2 p) {
  float v = 0., a = .5;
  for (int i = 0; i < 5; i++) {
    v += a * noise(p);
    p = mat2(1.6, 1.2, -1.2, 1.6) * p + 7.1;
    a *= .5;
  }
  return v;
}
float stars(vec2 p, float scale, float amount) {
  vec2 cell = floor(p * scale), f = fract(p * scale) - .5;
  float h = hash(cell);
  vec2 shift = vec2(hash(cell + 3.7), hash(cell + 9.2)) - .5;
  float glow = smoothstep(.09, .0, length(f - shift * .7));
  return step(1. - amount, h) * glow * (.55 + .45 * sin(time * (.6 + h) + h * 60.));
}

vec3 day(vec2 p, float w) {
  vec2 sun = vec2(w * .85, w < 1. ? .885 : .75);
  vec3 c = mix(vec3(1., .87, .70), vec3(.74, .87, .95), smoothstep(.14, .56, p.y));
  c = mix(c, vec3(.42, .67, .88), smoothstep(.45, 1.05, p.y));
  float d = distance(p, sun);
  c += vec3(1., .62, .28) * .30 * exp(-d * 4.6);
  vec2 q = vec2(p.x * 1.25 - time * .012, p.y * 3.1);
  float shape = fbm(q + fbm(q * 1.4 + time * .01) * .7);
  float cloud = smoothstep(.47, .80, shape) * smoothstep(.24, .5, p.y);
  float shade = fbm(q + vec2(.16, -.22));
  vec3 lit = mix(vec3(1., .985, .965), vec3(.80, .86, .92), smoothstep(.42, .76, shade));
  lit += vec3(.12, .05, .0) * exp(-d * 3.);
  c = mix(c, lit, cloud * .92);
  vec2 v = p - sun;
  float angle = atan(v.y, v.x);
  float ray = noise(vec2(angle * 9., time * .06)) * noise(vec2(angle * 23. + 4., time * .09));
  c += vec3(1., .82, .55) * ray * .34 * exp(-d * 1.5) * smoothstep(.02, .2, d);
  float r = w < 1. ? .032 : .046;
  c = mix(c, vec3(1., .97, .86), smoothstep(r + .012, r, d));
  c += vec3(1., .78, .42) * .35 * exp(-max(d - r, 0.) * 14.);
  return min(c, 1.);
}
vec3 night(vec2 p, float w) {
  vec2 moon = vec2(w * .82, w < 1. ? .885 : .76);
  vec3 c = mix(vec3(.17, .29, .43), vec3(.035, .078, .155), smoothstep(.12, .62, p.y));
  c = mix(c, vec3(.012, .028, .068), smoothstep(.5, 1.05, p.y));
  float band = exp(-pow((p.y - .38 - p.x * .3) * 4.2, 2.));
  c += vec3(.10, .13, .21) * band * fbm(p * 5.) * 1.3;
  float s = stars(p, 34., .13) + stars(p + 4., 68., .10) * .6 + stars(p + 9., 120., .1 + band * .3) * .5;
  c += vec3(.86, .93, 1.) * s * smoothstep(.2, .6, p.y);
  vec2 v = p - moon;
  float d = length(v), r = w < 1. ? .036 : .06;
  c += vec3(.42, .58, .80) * (.42 * exp(-d * 5.5) + .22 * exp(-d * 1.7));
  float sea = smoothstep(.42, .68, fbm(v * 26. + 3.));
  vec3 disk = mix(vec3(.99, .97, .90), vec3(.74, .76, .78), sea * .6);
  c = mix(c, disk, smoothstep(r, r - .004, d));
  vec2 q = vec2(p.x * 1.1 - time * .014, p.y * 3.8);
  float cloud = smoothstep(.46, .86, fbm(q + fbm(q * 1.3) * .8)) * smoothstep(.95, .3, p.y);
  c = mix(c, vec3(.10, .17, .27) + vec3(.40, .50, .62) * exp(-d * 2.8), cloud * .72);
  return c;
}
void main() {
  vec2 p = gl_FragCoord.xy / size.y + look * .012;
  float w = size.x / size.y;
  vec3 c = vec3(0.);
  if (mixing.x > .001) c += mixing.x * day(p, w);
  if (mixing.y > .001) c += mixing.y * night(p, w);
  c += (hash(gl_FragCoord.xy + fract(time)) - .5) / 90.;
  gl_FragColor = vec4(c, 1.);
}`;
  function start(gl) {
    const program = gl.createProgram();
    for (const [type, source] of [
      [gl.VERTEX_SHADER, vertex],
      [gl.FRAGMENT_SHADER, fragment],
    ]) {
      const shader = gl.createShader(type);
      gl.shaderSource(shader, source);
      gl.compileShader(shader);
      gl.attachShader(program, shader);
    }
    gl.linkProgram(program);
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) return null;
    gl.useProgram(program);
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer());
    gl.bufferData(
      gl.ARRAY_BUFFER,
      new Float32Array([-1, -1, 3, -1, -1, 3]),
      gl.STATIC_DRAW,
    );
    gl.enableVertexAttribArray(0);
    gl.bindAttribLocation(program, 0, "a");
    gl.vertexAttribPointer(
      gl.getAttribLocation(program, "a"),
      2,
      gl.FLOAT,
      false,
      0,
      0,
    );
    const at = (name) => gl.getUniformLocation(program, name);
    return {
      size: at("size"),
      time: at("time"),
      mixing: at("mixing"),
      look: at("look"),
    };
  }
  function random(seed) {
    return () => (seed = (seed * 16807) % 2147483647) / 2147483647;
  }
  // Overlapping circles read as a canopy once they share one fill.
  function canopy(seed, count, y, size) {
    const next = random(seed);
    let path = "";
    for (let i = 0; i < count; i++) {
      const r = size * (0.55 + next() * 0.75);
      const x = (i / (count - 1)) * 1720 - 60 + (next() - 0.5) * size;
      const cy = y - next() * size * 0.7;
      path += `M${(x - r).toFixed(1)} ${cy.toFixed(1)}a${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(2 * r).toFixed(1)} 0a${r.toFixed(1)} ${r.toFixed(1)} 0 1 0 ${(-2 * r).toFixed(1)} 0`;
    }
    return path;
  }
  function tree(x, ground, scale, seed) {
    const next = random(seed);
    const leaves = [];
    for (let i = 0; i < 26; i++) {
      const a = next() * Math.PI * 2,
        d = Math.sqrt(next());
      leaves.push([
        x + Math.cos(a) * d * 96 * scale,
        ground - 150 * scale + Math.sin(a) * d * 38 * scale,
        (15 + next() * 19) * scale,
      ]);
    }
    return { x, ground, scale, leaves };
  }
  const far = canopy(77, 58, 214, 26);
  const middle = canopy(4021, 46, 262, 28);
  const trees = [
    tree(505, 318, 1.12, 91),
    tree(1395, 322, 1.3, 5077),
    tree(60, 326, 1.4, 640),
  ];
  const windows = Array.from({ length: 3 * 18 }, (_, i) => ({
    x: 700 + (i % 18) * 30 + (i % 18 > 8 ? 70 : 0),
    y: 158 + Math.floor(i / 18) * 34,
    lit: [2, 3, 7, 12, 16, 20, 21, 25, 29, 33, 38, 39, 44, 50].includes(i),
  }));
  const land = `<svg
      class="land"
      viewBox="0 0 1600 340"
      preserveAspectRatio="xMidYMax slice"
      aria-hidden="true"
    >
      <g class="farLand">
        <path d="${far}" />
        <rect x="-60" y="212" width="1720" height="140" />
      </g>
      <g class="school">
        <path
          class="roof"
          d="M684 146 700 126H956V146zM1024 146V126H1290L1306 146z"
        />
        <rect class="wall" x="692" y="146" width="606" height="130" />
        <rect class="hall" x="950" y="108" width="80" height="168" />
        <path class="roof" d="M940 110 990 78 1040 110z" />
        <circle class="clock" cx="990" cy="128" r="10" />
        <path class="hands" d="M990 128V121M990 128H995" />
        ${[180, 214, 248]
          .map(
            (y) => `
          <path class="rail" d="M692 ${y}H950M1030 ${y}H1298" />`,
          )
          .join("")}
        ${windows
          .map(
            (w) => `
          <rect
            class="${w.lit ? "window lit" : "window"}"
            x="${w.x}"
            y="${w.y}"
            width="16"
            height="17"
          />`,
          )
          .join("")}
        <path class="door" d="M974 276V238a16 16 0 0 1 32 0V276z" />
      </g>
      <g class="middleLand">
        <path d="${middle}" />
        <rect x="-60" y="260" width="1720" height="100" />
      </g>
      <g class="flag">
        <path class="pole" d="M850 300V96" />
        <path
          class="cloth"
          d="M851 98Q866 92 881 98T911 98V118Q896 124 881 118T851 118z"
        >
          <animate
            attributeName="d"
            dur="3.6s"
            repeatCount="indefinite"
            values="M851 98Q866 92 881 98T911 98V118Q896 124 881 118T851 118z;M851 98Q866 104 881 98T909 96V116Q896 112 881 118T851 118z;M851 98Q866 92 881 98T911 98V118Q896 124 881 118T851 118z"
          />
        </path>
        <path
          class="star"
          d="m880 102 1.6 4.3 4.6.2-3.6 2.8 1.3 4.4-3.9-2.6-3.8 2.6 1.2-4.4-3.6-2.8 4.6-.2z"
        />
      </g>
      <g class="nearLand">
        ${trees
          .map(
            (t) => `
          <g>
            <path
              d="M${t.x - 7 * t.scale} ${t.ground + 20}Q${t.x - 2} ${t.ground - 60 * t.scale} ${t.x - 34 * t.scale} ${t.ground - 128 * t.scale}L${t.x} ${t.ground - 84 * t.scale}L${t.x + 40 * t.scale} ${t.ground - 134 * t.scale}Q${t.x + 6} ${t.ground - 58 * t.scale} ${t.x + 9 * t.scale} ${t.ground + 20}z"
            />
            ${t.leaves
              .map(
                ([x, y, r]) => `
              <circle cx="${x}" cy="${y}" r="${r}" />`,
              )
              .join("")}
            ${t.leaves
              .slice(0, 17)
              .map(
                ([x, y, r]) => `
              <ellipse
                class="blossom"
                cx="${x + r * 0.2}"
                cy="${y - r * 0.45}"
                rx="${r * 0.62}"
                ry="${r * 0.3}"
              />`,
              )
              .join("")}
          </g>`,
          )
          .join("")}
        <path d="M-60 312Q400 292 800 304T1660 298V360H-60z" />
      </g>
    </svg>`;
  // The sky and schoolyard hold still while people read.
  function createSky(host, first) {
    const box = document.createElement("div");
    box.className = "scene";
    box.innerHTML = `<canvas></canvas>${land}<div class="sceneVeil"></div>`;
    host.append(box);
    const root = { current: box };
    const canvas = { current: box.querySelector("canvas") };
    const target = { current: first };
    const wake = { current: () => {} };
    const setFlat = (on) => box.classList.toggle("flat", on);
    const run = () => {
      const el = canvas.current;
      const gl = el.getContext("webgl", {
        antialias: false,
        alpha: false,
        powerPreference: "low-power",
      });
      const uniforms = gl && start(gl);
      if (!gl || !uniforms) {
        setFlat(true);
        return;
      }
      const still = matchMedia("(prefers-reduced-motion: reduce)");
      const weights = skies.map((s) => (s.id === target.current.scene ? 1 : 0));
      let frame = 0,
        previous = 0,
        clock = 40,
        slow = 0,
        frozen = false;
      const look = [0, 0],
        aim = [0, 0];
      function resize() {
        const ratio = Math.min(1, 1100 / innerWidth);
        el.width = Math.max(1, Math.round(el.clientWidth * ratio));
        el.height = Math.max(1, Math.round(el.clientHeight * ratio));
        gl.viewport(0, 0, el.width, el.height);
        wake.current();
      }
      function draw(now) {
        frame = 0;
        const gap = previous ? now - previous : 33;
        if (gap < 30) {
          frame = requestAnimationFrame(draw);
          return;
        }
        previous = now;
        // Weak graphics hardware gets a still sky instead of a stuttering page.
        if (gap > 110 && gap < 2000) slow++;
        else slow = Math.max(0, slow - 0.2);
        if (slow > 8) frozen = true;
        const seconds = Math.min(gap, 60) / 1000;
        const quiet = still.matches || frozen;
        if (!quiet) clock += seconds;
        let settled = true;
        skies.forEach((s, i) => {
          const goal = s.id === target.current.scene ? 1 : 0;
          const step = quiet ? 1 : seconds / 0.9;
          weights[i] += Math.max(-step, Math.min(step, goal - weights[i]));
          if (weights[i] !== goal) settled = false;
        });
        look.forEach((value, i) => (look[i] += (aim[i] - value) * 0.07));
        if (!quiet) {
          root.current?.style.setProperty("--lookX", look[0].toFixed(4));
          root.current?.style.setProperty("--lookY", look[1].toFixed(4));
        }
        gl.uniform2f(uniforms.size, el.width, el.height);
        gl.uniform1f(uniforms.time, clock);
        gl.uniform2f(uniforms.mixing, weights[0], weights[1]);
        gl.uniform2f(uniforms.look, look[0], look[1]);
        gl.drawArrays(gl.TRIANGLES, 0, 3);
        if (!document.hidden && (!settled || (!quiet && !target.current.calm)))
          frame = requestAnimationFrame(draw);
      }
      wake.current = () => {
        if (frame) return;
        previous = 0;
        frame = requestAnimationFrame(draw);
      };
      const move = (e) => {
        if (e.pointerType !== "mouse") return;
        aim[0] = (e.clientX / innerWidth) * 2 - 1;
        aim[1] = 1 - (e.clientY / innerHeight) * 2;
      };
      const lost = (e) => {
        e.preventDefault();
        cancelAnimationFrame(frame);
        wake.current = () => {};
        setFlat(true);
      };
      const visible = () => wake.current();
      const observer = new ResizeObserver(resize);
      observer.observe(el);
      addEventListener("pointermove", move);
      el.addEventListener("webglcontextlost", lost);
      document.addEventListener("visibilitychange", visible);
      still.addEventListener("change", visible);
      return () => {
        wake.current = () => {};
        cancelAnimationFrame(frame);
        observer.disconnect();
        removeEventListener("pointermove", move);
        el.removeEventListener("webglcontextlost", lost);
        document.removeEventListener("visibilitychange", visible);
        still.removeEventListener("change", visible);
      };
    };
    const stop = run();
    return {
      update(next) {
        target.current = next;
        box.classList.toggle("calm", next.calm);
        wake.current();
      },
      remove() {
        stop?.();
        box.remove();
      },
    };
  }
  // Only the two skies have a background. They share one canvas and cross-fade.
  window.createBackdrop = (host) => {
    let current = null;
    return (next) => {
      if (!skies.some((sky) => sky.id === next.scene)) {
        current?.remove();
        current = null;
        return;
      }
      current ??= createSky(host, next);
      current.update(next);
    };
  };
})();
