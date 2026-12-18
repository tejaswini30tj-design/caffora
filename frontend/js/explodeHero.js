/**
 * Interactive 3D Hover-Exploding Healthy Bowl Controller
 * - Move cursor over the stoneware bowl -> smooth cinematic ingredient explosion
 * - Hover any ingredient callout -> highlights layer & shows provenance notes
 * - Move cursor away or scroll down -> folds ingredients gently back into the bowl
 * - Touch devices: tap bowl to toggle explode/settle smoothly
 */

const INGREDIENT_NOTES = {
  settled: {
    kicker: 'Morning Harvest',
    title: 'Harvest Oats & Berry Bowl',
    desc: 'Stone-soaked oats, chilled vanilla-oat yogurt, toasted nuts, omega seeds, and fresh Nilgiri berries served in handmade stoneware.',
    spec: '₹360 · 460 kcal · High Fiber',
  },
  exploded: {
    kicker: 'Five Whole Layers',
    title: 'Deconstructed Harvest Bowl',
    desc: 'Hover across any suspended layer to read its local Karnataka sourcing, protein profile, and harvest preparation.',
    spec: 'Nilgiri & Kodagu Sourcing',
  },
  fruits: {
    kicker: 'Layer 05 · Nilgiri Orchard',
    title: 'Fresh Figs & Berries',
    desc: 'Hand-picked morning blueberries, ripe halved figs, and Mahabaleshwar strawberries packed with natural polyphenols and crisp acidity.',
    spec: 'Fresh Daily · Antioxidant Rich',
  },
  nuts: {
    kicker: 'Layer 04 · Crunch & Whole Grain',
    title: 'Rolled Oats, Almonds & Walnuts',
    desc: 'Dry-toasted whole rolled oats paired with raw almonds and Kashmiri walnut halves for slow-release morning energy and healthy fats.',
    spec: '14g Plant Protein · Zero Refined Oil',
  },
  seeds: {
    kicker: 'Layer 03 · Sprouted Superfoods',
    title: 'Pumpkin, Chia & Flax Seeds',
    desc: 'Lightly toasted green pumpkin pepitas, black chia seeds, and golden flax delivering natural magnesium, zinc, and omega-3s.',
    spec: 'Omega-3 & Magnesium Dense',
  },
  yogurt: {
    kicker: 'Layer 02 · Probiotic Base',
    title: 'Oat & Greek Yogurt Swirl',
    desc: 'Cold-cultured thick Greek yogurt whipped with house-pressed oat milk and vanilla bean—ask for our 100% cashew-coconut vegan whip.',
    spec: 'Live Cultures · Vegan Option',
  },
  honey: {
    kicker: 'Layer 01 · Wild Nectar Crown',
    title: 'Raw Coorg Forest Honey',
    desc: 'Unfiltered multi-floral blossom honey harvested sustainably from Kodagu coffee estates—floral amber sweetness with zero refined sugar.',
    spec: 'Unheated · Single-Origin Coorg',
  },
};

function clamp(v, min = 0, max = 1) {
  return Math.max(min, Math.min(max, v));
}

function easeOutBack(t) {
  const c1 = 1.15;
  const c3 = c1 + 1;
  return 1 + c3 * Math.pow(t - 1, 3) + c1 * Math.pow(t - 1, 2);
}

function easeOutCubic(t) {
  return 1 - Math.pow(1 - t, 3);
}

function easeInOutQuad(t) {
  return t < 0.5 ? 2 * t * t : 1 - Math.pow(-2 * t + 2, 2) / 2;
}

export function initExplodeHero() {
  const heroSection = document.getElementById('hero-runway');
  const stageWrap = document.getElementById('cup-stage-wrap');
  const cupFrame = document.getElementById('cup-frame');
  const plateSettled = document.getElementById('plate-settled');
  const plateExploded = document.getElementById('plate-exploded');
  const hoverZone = document.getElementById('bowl-hover-zone');
  const ambientGlow = document.getElementById('hero-ambient-glow');
  const fxCanvas = document.getElementById('hero-fx-canvas');
  const ctx = fxCanvas.getContext('2d');

  const inspectorCard = document.getElementById('inspector-card');
  const inspectorKicker = document.getElementById('inspector-kicker');
  const inspectorTitle = document.getElementById('inspector-title');
  const inspectorDesc = document.getElementById('inspector-desc');
  const inspectorSpec = document.getElementById('inspector-spec');

  const callouts = Array.from(document.querySelectorAll('.callout-item'));

  const layers = [
    {
      key: 'yogurt',
      el: document.getElementById('layer-yogurt'),
      start: 0.05,
      end: 0.7,
      dropY: 16,
      rot: -8,
      depth: 22,
      floatPhase: 0.2,
      floatAmp: 2.8,
    },
    {
      key: 'seeds',
      el: document.getElementById('layer-seeds'),
      start: 0.14,
      end: 0.8,
      dropY: 27,
      rot: 7,
      depth: 36,
      floatPhase: 1.4,
      floatAmp: 3.4,
    },
    {
      key: 'nuts',
      el: document.getElementById('layer-nuts'),
      start: 0.22,
      end: 0.9,
      dropY: 38,
      rot: -10,
      depth: 50,
      floatPhase: 2.7,
      floatAmp: 3.8,
    },
    {
      key: 'fruits',
      el: document.getElementById('layer-fruits'),
      start: 0.3,
      end: 1.0,
      dropY: 50,
      rot: 12,
      depth: 66,
      floatPhase: 3.9,
      floatAmp: 4.5,
    },
  ];

  let isExploded = false;
  let baseProgress = 0;
  let baseTarget = 0;
  let scrollRetract = 0;
  let effectiveP = 0;
  let prevEffectiveP = 0;
  let activeLayer = null;
  let leaveTimer = null;

  let mouseTargetX = 0;
  let mouseTargetY = 0;
  let mouseX = 0;
  let mouseY = 0;

  const particles = [];

  function resizeCanvas() {
    const rect = cupFrame.getBoundingClientRect();
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    fxCanvas.width = Math.max(1, Math.floor(rect.width * dpr));
    fxCanvas.height = Math.max(1, Math.floor(rect.height * dpr));
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resizeCanvas();
  window.addEventListener('resize', resizeCanvas);

  function setInspector(key) {
    const data = INGREDIENT_NOTES[key] || INGREDIENT_NOTES.settled;
    inspectorKicker.textContent = data.kicker;
    inspectorTitle.textContent = data.title;
    inspectorDesc.textContent = data.desc;
    inspectorSpec.textContent = data.spec;
    inspectorCard.classList.toggle('is-active', key !== 'settled');
  }

  function highlightLayer(key) {
    activeLayer = key;
    layers.forEach((l) => {
      if (!key) {
        l.el.classList.remove('is-dimmed', 'is-focused');
      } else if (key === 'honey') {
        l.el.classList.add('is-dimmed');
        l.el.classList.remove('is-focused');
      } else if (l.key === key) {
        l.el.classList.add('is-focused');
        l.el.classList.remove('is-dimmed');
      } else {
        l.el.classList.add('is-dimmed');
        l.el.classList.remove('is-focused');
      }
    });
    callouts.forEach((c) => {
      c.classList.toggle('active', c.dataset.layer === key);
    });
    if (key) {
      setInspector(key);
    } else {
      setInspector(effectiveP > 0.55 ? 'exploded' : 'settled');
    }
  }

  function spawnBurst(direction, count = 24) {
    const w = cupFrame.clientWidth;
    const h = cupFrame.clientHeight;
    if (!w || !h) return;
    for (let i = 0; i < count; i++) {
      const paletteChoice = Math.random();
      const color =
        paletteChoice > 0.65
          ? '239, 192, 125'
          : paletteChoice > 0.3
          ? '250, 244, 232'
          : '132, 169, 114';
      particles.push({
        isMist: false,
        x: w * (0.48 + (Math.random() - 0.5) * 0.28),
        y: direction > 0 ? h * (0.58 + Math.random() * 0.1) : h * (0.14 + Math.random() * 0.44),
        vx: (Math.random() - 0.5) * 2.4,
        vy: direction > 0 ? -(2.1 + Math.random() * 5.0) : 2.3 + Math.random() * 4.2,
        size: 1.6 + Math.random() * 2.8,
        alpha: 0.78,
        life: 0,
        maxLife: 34 + Math.random() * 26,
        color,
      });
    }
  }

  function spawnAmbientPollen() {
    const w = cupFrame.clientWidth;
    const h = cupFrame.clientHeight;
    if (!w || !h || particles.length > 48) return;
    particles.push({
      isMist: true,
      x: w * (0.2 + Math.random() * 0.6),
      y: h * (0.35 + Math.random() * 0.35),
      vx: (Math.random() - 0.5) * 0.28,
      vy: -(0.22 + Math.random() * 0.32),
      size: 1.4 + Math.random() * 2.2,
      alpha: 0.24 + Math.random() * 0.18,
      life: 0,
      maxLife: 100 + Math.random() * 60,
      wobblePhase: Math.random() * Math.PI * 2,
      color: '239, 208, 145',
    });
  }

  function setExplodeState(shouldExplode) {
    clearTimeout(leaveTimer);
    if (shouldExplode === isExploded) return;
    isExploded = shouldExplode;
    baseTarget = shouldExplode ? 1 : 0;

    if (shouldExplode) {
      spawnBurst(1, 28);
      setInspector('exploded');
    } else {
      highlightLayer(null);
      spawnBurst(-1, 18);
      setInspector('settled');
    }
  }

  // Track real touch interaction so synthetic mouseenter doesn't double-toggle a phone tap
  let lastTouchTs = 0;
  hoverZone.addEventListener(
    'touchstart',
    () => {
      lastTouchTs = performance.now();
    },
    { passive: true }
  );

  // Hovering directly over the bowl (or moving into floating layers/callouts) keeps it exploded
  hoverZone.addEventListener('mouseenter', () => {
    if (performance.now() - lastTouchTs < 650) return;
    setExplodeState(true);
  });

  stageWrap.addEventListener('mouseenter', () => {
    clearTimeout(leaveTimer);
  });

  stageWrap.addEventListener('mouseleave', (e) => {
    // Allow moving onto right-side inspector or callout items smoothly without collapsing prematurely
    const next = e.relatedTarget;
    if (next && next.closest && next.closest('.callout-item, .hero-inspector')) {
      return;
    }
    leaveTimer = setTimeout(() => {
      setExplodeState(false);
    }, 240);
  });

  // Also support tap/click on bowl for touch devices or deliberate toggle
  hoverZone.addEventListener('click', () => {
    setExplodeState(!isExploded);
  });

  // Callout hover inspection
  callouts.forEach((c) => {
    const layerKey = c.dataset.layer;
    c.addEventListener('mouseenter', () => {
      clearTimeout(leaveTimer);
      if (effectiveP > 0.55) highlightLayer(layerKey);
    });
    c.addEventListener('mouseleave', (e) => {
      const next = e.relatedTarget;
      if (effectiveP > 0.55) highlightLayer(null);
      if (!next || !next.closest || !next.closest('.cup-stage-wrap, .callout-item')) {
        leaveTimer = setTimeout(() => setExplodeState(false), 280);
      }
    });
    c.addEventListener('click', (e) => {
      e.stopPropagation();
      if (effectiveP > 0.55) {
        highlightLayer(activeLayer === layerKey ? null : layerKey);
      }
    });
  });

  document.getElementById('hero-stage').addEventListener('mousemove', (e) => {
    const rect = stageWrap.getBoundingClientRect();
    const cx = rect.left + rect.width / 2;
    const cy = rect.top + rect.height / 2;
    mouseTargetX = clamp((e.clientX - cx) / (window.innerWidth * 0.45), -1, 1);
    mouseTargetY = clamp((e.clientY - cy) / (window.innerHeight * 0.45), -1, 1);
  });

  document.getElementById('hero-stage').addEventListener('mouseleave', () => {
    mouseTargetX = 0;
    mouseTargetY = 0;
  });

  // Scrolling down folds exploded ingredients smoothly back into the bowl
  function updateScrollRetract() {
    const rect = heroSection.getBoundingClientRect();
    const heroH = Math.max(1, heroSection.offsetHeight);
    scrollRetract = clamp(-rect.top / (heroH * 0.55), 0, 1);
  }

  window.addEventListener('scroll', updateScrollRetract, { passive: true });
  updateScrollRetract();

  let lastTime = performance.now();
  let mistTimer = 0;

  function renderFrame(now) {
    const dt = Math.min(0.05, (now - lastTime) / 1000);
    lastTime = now;

    const speed = baseTarget > baseProgress ? 2.9 : 3.2;
    if (Math.abs(baseTarget - baseProgress) > 0.0005) {
      baseProgress += (baseTarget - baseProgress) * Math.min(1, dt * speed * 2.1);
      if (Math.abs(baseTarget - baseProgress) < 0.002) {
        baseProgress = baseTarget;
      }
    }

    const retractCurve = easeInOutQuad(scrollRetract);
    effectiveP = clamp(baseProgress * (1 - retractCurve), 0, 1);

    const velocity = effectiveP - prevEffectiveP;
    if (Math.abs(velocity) > 0.015 && Math.random() > 0.45) {
      spawnBurst(velocity > 0 ? 1 : -1, 3);
    }
    prevEffectiveP = effectiveP;

    mouseX += (mouseTargetX - mouseX) * Math.min(1, dt * 7);
    mouseY += (mouseTargetY - mouseY) * Math.min(1, dt * 7);

    const tiltX = -mouseY * 3.8;
    const tiltY = mouseX * 4.5;
    cupFrame.style.transform = `rotateX(${tiltX.toFixed(2)}deg) rotateY(${tiltY.toFixed(2)}deg)`;

    const settledScale = 1.03 - effectiveP * 0.03;
    plateSettled.style.transform = `scale(${settledScale.toFixed(4)})`;

    const crossFade = clamp((effectiveP - 0.02) / 0.34, 0, 1);
    plateExploded.style.opacity = crossFade.toFixed(3);
    plateSettled.style.opacity = (1 - crossFade * 0.96).toFixed(3);

    ambientGlow.style.opacity = (0.65 + effectiveP * 0.45).toFixed(3);

    const tSec = now * 0.001;
    layers.forEach((layer) => {
      const localRaw = clamp((effectiveP - layer.start) / (layer.end - layer.start), 0, 1);
      const local = easeOutBack(localRaw);
      const opacity = clamp(localRaw * 2.8, 0, 1);

      const dropPct = (1 - local) * layer.dropY;
      const scaleVal = 0.25 + 0.75 * clamp(local, 0, 1.08);
      const rotDeg = (1 - easeOutCubic(localRaw)) * layer.rot;

      const floatY = Math.sin(tSec * 1.35 + layer.floatPhase) * layer.floatAmp * localRaw;
      const paraX = mouseX * layer.depth * 0.26 * (0.35 + 0.65 * localRaw);
      const paraY = mouseY * layer.depth * 0.22 * (0.35 + 0.65 * localRaw);

      layer.el.style.opacity = opacity.toFixed(3);
      layer.el.style.transform = `translate3d(${paraX.toFixed(1)}px, calc(${dropPct.toFixed(2)}% + ${(
        floatY + paraY
      ).toFixed(1)}px), ${(layer.depth * localRaw).toFixed(1)}px) scale(${scaleVal.toFixed(
        4
      )}) rotate(${rotDeg.toFixed(2)}deg)`;
    });

    callouts.forEach((c, idx) => {
      const threshold = 0.7 + idx * 0.03;
      c.classList.toggle('visible', effectiveP >= threshold);
    });

    if (!activeLayer) {
      if (effectiveP > 0.68 && inspectorTitle.textContent === INGREDIENT_NOTES.settled.title) {
        setInspector('exploded');
      } else if (
        effectiveP < 0.15 &&
        inspectorTitle.textContent === INGREDIENT_NOTES.exploded.title
      ) {
        setInspector('settled');
      }
    }

    const w = cupFrame.clientWidth;
    const h = cupFrame.clientHeight;
    ctx.clearRect(0, 0, w, h);

    mistTimer += dt;
    if (mistTimer > 0.26) {
      mistTimer = 0;
      spawnAmbientPollen();
    }

    for (let i = particles.length - 1; i >= 0; i--) {
      const p = particles[i];
      p.life += 1;
      if (p.life >= p.maxLife) {
        particles.splice(i, 1);
        continue;
      }
      const prog = p.life / p.maxLife;
      if (p.isMist) {
        p.x += p.vx + Math.sin(tSec * 1.6 + p.wobblePhase) * 0.22;
        p.y += p.vy;
        const fade = Math.sin(prog * Math.PI) * p.alpha;
        ctx.fillStyle = `rgba(${p.color}, ${fade.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
        ctx.fill();
      } else {
        p.vy += 0.13;
        p.x += p.vx;
        p.y += p.vy;
        const a = (1 - prog) * p.alpha;
        ctx.fillStyle = `rgba(${p.color}, ${a.toFixed(3)})`;
        ctx.beginPath();
        ctx.arc(p.x, p.y, p.size, 0, Math.PI * 2);
        ctx.fill();
      }
    }

    requestAnimationFrame(renderFrame);
  }

  requestAnimationFrame(renderFrame);
}
