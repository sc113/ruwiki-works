const speed = .82;
const palettes = {
  dark: ['#090c1e', '#23447d', '#24838c', '#8354af', '#612f53', '#121830'],
  light: ['#f9fafb', '#b5c0cd', '#e5ebf1', '#aebaca', '#d3dce5', '#fafbfd'],
};

export function attachLandingGradient(layer) {
  const reducedMotion = matchMedia('(prefers-reduced-motion: reduce)');
  let mount;
  let parseColor;
  let loading = false;
  let disposeTimer;

  const visible = () => document.body.classList.contains('landing') && !reducedMotion.matches;
  const colors = () => palettes[document.documentElement.dataset.theme === 'light' ? 'light' : 'dark'].map(parseColor);

  function dispose() {
    mount?.dispose();
    mount = undefined;
    layer.removeAttribute('data-paper-shader');
  }

  async function start() {
    if (loading) return;
    loading = true;
    try {
      const {ShaderMount, meshGradientFragmentShader, getShaderColorFromString, ShaderFitOptions, defaultObjectSizing} =
        await import('./vendor/paper-shaders/mesh-gradient.mjs');
      if (!visible()) return;

      parseColor = getShaderColorFromString;
      const initialColors = colors();
      const pixelBudget = matchMedia('(pointer: coarse)').matches ? 460800 : 921600;
      mount = new ShaderMount(layer, meshGradientFragmentShader, {
        u_colors: initialColors,
        u_colorsCount: initialColors.length,
        u_distortion: .68,
        u_swirl: .62,
        u_grainMixer: .1,
        u_grainOverlay: .06,
        u_fit: ShaderFitOptions.cover,
        u_scale: 1.12,
        u_rotation: -16,
        u_originX: defaultObjectSizing.originX,
        u_originY: defaultObjectSizing.originY,
        u_worldWidth: defaultObjectSizing.worldWidth,
        u_worldHeight: defaultObjectSizing.worldHeight,
        u_offsetX: defaultObjectSizing.offsetX,
        u_offsetY: defaultObjectSizing.offsetY,
      }, {alpha: false}, speed, 0, 1, pixelBudget);
    } catch {
      layer.replaceChildren();
    } finally {
      loading = false;
    }
  }

  function sync() {
    clearTimeout(disposeTimer);
    if (visible()) {
      if (mount) mount.setSpeed(speed);
      else void start();
    } else {
      mount?.setSpeed(0);
      if (reducedMotion.matches) dispose();
      else if (mount) disposeTimer = setTimeout(dispose, 500);
    }
  }

  layer.addEventListener('webglcontextlost', dispose, {capture: true});
  reducedMotion.addEventListener('change', sync);
  window.addEventListener('kartoteka:themechange', () => {
    mount?.setUniforms({u_colors: colors()});
  });
  return sync;
}
