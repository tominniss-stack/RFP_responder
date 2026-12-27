/**
 * White-label branding utilities.
 * Converts hex colours to RGB channel triplets matching index.css tokens,
 * applies full surface/font/radius theme overrides on <html>, and computes
 * WCAG 2.2 AA contrast ratios.
 */

export const DEFAULT_AGENCY_NAME = 'Another Marketing Agency';
export const DEFAULT_PRODUCT_TAGLINE = 'RFP Response Assistant';

export const DEFAULT_THEME_HEX = {
  accent: '#0B6670',
  accentDark: '#4FD1DB',
  danger: '#B42318',
  warning: '#B45309',
  success: '#1E7F4F',
};

export const SWATCH_BACKGROUNDS = {
  light: '#F6F5F2',
  dark: '#181B20',
};

export const SURFACE_TONES = {
  stone: {
    label: 'Warm stone (default)',
    light: {
      canvas: '#F6F5F2',
      surface: '#FFFFFF',
      raised: '#EEEDE8',
      border: '#DDDBD4',
      borderStrong: '#858B98',
    },
    dark: {
      canvas: '#0F1114',
      surface: '#181B20',
      raised: '#22262D',
      border: '#2C313A',
      borderStrong: '#6E7584',
    },
  },
  parchment: {
    label: 'Editorial parchment',
    light: {
      canvas: '#EFEAE0',
      surface: '#FBF9F4',
      raised: '#E6DFD1',
      border: '#D5CCB9',
      borderStrong: '#7E7565',
    },
    dark: {
      canvas: '#101512',
      surface: '#171E1A',
      raised: '#212B25',
      border: '#2C3931',
      borderStrong: '#6C7D73',
    },
  },
  slate: {
    label: 'Cool steel slate',
    light: {
      canvas: '#EAF0F6',
      surface: '#FFFFFF',
      raised: '#DFE7F0',
      border: '#CBD5E1',
      borderStrong: '#64748B',
    },
    dark: {
      canvas: '#0C1220',
      surface: '#131B2E',
      raised: '#1B263F',
      border: '#283654',
      borderStrong: '#64779C',
    },
  },
  neutral: {
    label: 'Stark architectural grey',
    light: {
      canvas: '#F4F4F5',
      surface: '#FFFFFF',
      raised: '#E8E8EB',
      border: '#D4D4D8',
      borderStrong: '#71717A',
    },
    dark: {
      canvas: '#121011',
      surface: '#1B1719',
      raised: '#262023',
      border: '#352D31',
      borderStrong: '#7C6E75',
    },
  },
};

export const FONT_PRESETS = {
  sans: {
    label: 'Inter (clean sans)',
    display: "'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
    body: "'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
  },
  serif: {
    label: 'Newsreader + Inter (editorial serif)',
    display: "'Newsreader', Georgia, 'Times New Roman', serif",
    body: "'Inter', -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif",
  },
  plex: {
    label: 'IBM Plex Sans (technical)',
    display: "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
    body: "'IBM Plex Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', sans-serif",
  },
};

export const RADIUS_PRESETS = {
  sharp: { label: 'Sharp (editorial)', card: '0.125rem', control: '0.125rem' },
  balanced: { label: 'Balanced (default)', card: '0.5rem', control: '0.375rem' },
  soft: { label: 'Soft (modern)', card: '0.875rem', control: '0.625rem' },
};

const BRAND_CSS_VARS = [
  '--color-canvas',
  '--color-surface',
  '--color-surface-raised',
  '--color-border',
  '--color-border-strong',
  '--color-accent',
  '--color-accent-hover',
  '--color-accent-ink',
  '--color-accent-soft',
  '--color-danger',
  '--color-danger-soft',
  '--color-warning',
  '--color-warning-soft',
  '--color-success',
  '--color-success-soft',
  '--font-display',
  '--font-body',
  '--radius-card',
  '--radius-control',
];

const HEX_RE = /^#[0-9a-fA-F]{6}$/;

export function isValidHex(hex) {
  return typeof hex === 'string' && HEX_RE.test(hex.trim());
}

export function hexToRgb(hex) {
  if (!isValidHex(hex)) return null;
  const clean = hex.trim().slice(1);
  return [
    parseInt(clean.slice(0, 2), 16),
    parseInt(clean.slice(2, 4), 16),
    parseInt(clean.slice(4, 6), 16),
  ];
}

export function rgbToHex([r, g, b]) {
  const clamp = (n) => Math.max(0, Math.min(255, Math.round(n)));
  return (
    '#' +
    [clamp(r), clamp(g), clamp(b)]
      .map((n) => n.toString(16).padStart(2, '0'))
      .join('')
      .toUpperCase()
  );
}

export function rgbTriplet(rgb) {
  return `${Math.round(rgb[0])} ${Math.round(rgb[1])} ${Math.round(rgb[2])}`;
}

function relativeLuminance([r, g, b]) {
  const channel = (v) => {
    const s = v / 255;
    return s <= 0.03928 ? s / 12.92 : Math.pow((s + 0.055) / 1.055, 2.4);
  };
  return 0.2126 * channel(r) + 0.7152 * channel(g) + 0.0722 * channel(b);
}

export function contrastRatio(rgbA, rgbB) {
  const l1 = relativeLuminance(rgbA);
  const l2 = relativeLuminance(rgbB);
  const lighter = Math.max(l1, l2);
  const darker = Math.min(l1, l2);
  return (lighter + 0.05) / (darker + 0.05);
}

function surfaceRgbFor(toneKey, isDark) {
  const tone = SURFACE_TONES[toneKey] || SURFACE_TONES.stone;
  return hexToRgb(isDark ? tone.dark.surface : tone.light.surface);
}

function canvasRgbFor(toneKey, isDark) {
  const tone = SURFACE_TONES[toneKey] || SURFACE_TONES.stone;
  return hexToRgb(isDark ? tone.dark.canvas : tone.light.canvas);
}

function mixRgb(a, b, ratio) {
  return [
    a[0] + (b[0] - a[0]) * ratio,
    a[1] + (b[1] - a[1]) * ratio,
    a[2] + (b[2] - a[2]) * ratio,
  ];
}

function pickInkRgb(bgRgb) {
  const white = [255, 255, 255];
  const dark = [15, 17, 20];
  return contrastRatio(bgRgb, white) >= contrastRatio(bgRgb, dark) ? white : dark;
}

function adaptForDark(rgb, darkSurfaceRgb) {
  if (contrastRatio(rgb, darkSurfaceRgb) >= 4.5) return rgb;
  for (let step = 0.1; step <= 0.85; step += 0.05) {
    const candidate = mixRgb(rgb, [236, 238, 241], step);
    if (contrastRatio(candidate, darkSurfaceRgb) >= 4.8) return candidate;
  }
  return mixRgb(rgb, [236, 238, 241], 0.75);
}

export function contrastAgainstSurface(hex, isDark = false, autoAdapt = false, surfaceTone = 'stone') {
  const rgb = hexToRgb(hex);
  if (!rgb) return null;
  const surf = surfaceRgbFor(surfaceTone, isDark);
  const effective = isDark && autoAdapt ? adaptForDark(rgb, surf) : rgb;
  return contrastRatio(effective, surf);
}

function applyTokenPair(rootStyle, name, hex, isDark, isAccent = false, darkOverrideHex = '', surfaceTone = 'stone') {
  const baseRgb = hexToRgb(hex);
  if (!baseRgb) {
    rootStyle.removeProperty(`--color-${name}`);
    rootStyle.removeProperty(`--color-${name}-soft`);
    if (isAccent) {
      rootStyle.removeProperty('--color-accent-hover');
      rootStyle.removeProperty('--color-accent-ink');
    }
    return;
  }

  const surfRgb = surfaceRgbFor(surfaceTone, isDark);
  const canvRgb = canvasRgbFor(surfaceTone, isDark);

  let effectiveRgb = baseRgb;
  if (isDark) {
    const darkRgb = hexToRgb(darkOverrideHex);
    effectiveRgb = adaptForDark(darkRgb || baseRgb, surfRgb);
  }

  const softRgb = isDark
    ? mixRgb(effectiveRgb, canvRgb, 0.82)
    : mixRgb(effectiveRgb, surfRgb, 0.88);

  rootStyle.setProperty(`--color-${name}`, rgbTriplet(effectiveRgb));
  rootStyle.setProperty(`--color-${name}-soft`, rgbTriplet(softRgb));

  if (isAccent) {
    const hoverRgb = isDark
      ? mixRgb(effectiveRgb, [255, 255, 255], 0.18)
      : mixRgb(effectiveRgb, [0, 0, 0], 0.22);
    const inkRgb = pickInkRgb(effectiveRgb);
    rootStyle.setProperty('--color-accent-hover', rgbTriplet(hoverRgb));
    rootStyle.setProperty('--color-accent-ink', rgbTriplet(inkRgb));
  }
}

export function clearBrandingOverrides() {
  const rootStyle = document.documentElement.style;
  BRAND_CSS_VARS.forEach((v) => rootStyle.removeProperty(v));
}

export function applyBranding(branding, isDark = false) {
  if (!branding) {
    clearBrandingOverrides();
    return;
  }
  const rootStyle = document.documentElement.style;
  const toneKey = SURFACE_TONES[branding.surface_tone] ? branding.surface_tone : 'stone';
  const tone = SURFACE_TONES[toneKey];

  if (toneKey === 'stone') {
    ['canvas', 'surface', 'surface-raised', 'border', 'border-strong'].forEach((k) =>
      rootStyle.removeProperty(`--color-${k}`)
    );
  } else {
    const palette = isDark ? tone.dark : tone.light;
    rootStyle.setProperty('--color-canvas', rgbTriplet(hexToRgb(palette.canvas)));
    rootStyle.setProperty('--color-surface', rgbTriplet(hexToRgb(palette.surface)));
    rootStyle.setProperty('--color-surface-raised', rgbTriplet(hexToRgb(palette.raised)));
    rootStyle.setProperty('--color-border', rgbTriplet(hexToRgb(palette.border)));
    rootStyle.setProperty('--color-border-strong', rgbTriplet(hexToRgb(palette.borderStrong)));
  }

  applyTokenPair(rootStyle, 'accent', branding.accent_color, isDark, true, branding.accent_dark_color, toneKey);
  applyTokenPair(rootStyle, 'danger', branding.danger_color, isDark, false, '', toneKey);
  applyTokenPair(rootStyle, 'warning', branding.warning_color, isDark, false, '', toneKey);
  applyTokenPair(rootStyle, 'success', branding.success_color, isDark, false, '', toneKey);

  const font = FONT_PRESETS[branding.font_preset] || FONT_PRESETS.sans;
  rootStyle.setProperty('--font-display', font.display);
  rootStyle.setProperty('--font-body', font.body);

  const radius = RADIUS_PRESETS[branding.radius_preset] || RADIUS_PRESETS.balanced;
  rootStyle.setProperty('--radius-card', radius.card);
  rootStyle.setProperty('--radius-control', radius.control);

  const name = (branding.agency_name || DEFAULT_AGENCY_NAME).trim();
  const tagline = (branding.product_tagline || DEFAULT_PRODUCT_TAGLINE).trim();
  document.title = `${name} — ${tagline}`;

  // Dynamic favicon synced to uploaded brand logo (reverts cleanly when unset)
  try {
    let iconLink = document.querySelector("link[rel='icon']");
    if (branding.logo_light && branding.logo_light.startsWith('data:image/')) {
      if (!iconLink) {
        iconLink = document.createElement('link');
        iconLink.rel = 'icon';
        document.head.appendChild(iconLink);
      }
      if (!iconLink.dataset.defaultHref) iconLink.dataset.defaultHref = iconLink.getAttribute('href') || '';
      iconLink.setAttribute('href', branding.logo_light);
    } else if (iconLink && iconLink.dataset.defaultHref !== undefined) {
      if (iconLink.dataset.defaultHref) iconLink.setAttribute('href', iconLink.dataset.defaultHref);
      else iconLink.remove();
    }
  } catch {
    // Non-fatal in SSR or restricted DOM contexts
  }
}

export function svgToDataUri(svgMarkup) {
  const bytes = new TextEncoder().encode(svgMarkup.trim());
  let binary = '';
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return `data:image/svg+xml;base64,${btoa(binary)}`;
}

// Visually distinct white-label presets — each changes surface tone, typography,
// corner geometry, logo mark, and semantic palette together.
export const BRAND_PRESETS = [
  {
    id: 'default',
    label: 'Default (Teal / Stone)',
    agency_name: DEFAULT_AGENCY_NAME,
    product_tagline: DEFAULT_PRODUCT_TAGLINE,
    surface_tone: 'stone',
    font_preset: 'sans',
    radius_preset: 'balanced',
    accent_color: '',
    accent_dark_color: '',
    danger_color: '',
    warning_color: '',
    success_color: '',
    logo_light: '',
    logo_dark: '',
  },
  {
    id: 'alder-finch',
    label: 'Alder & Finch (Forest / Parchment / Serif)',
    agency_name: 'Alder & Finch Advisory',
    product_tagline: 'Bid & Tender Desk',
    surface_tone: 'parchment',
    font_preset: 'serif',
    radius_preset: 'sharp',
    accent_color: '#14532D',
    accent_dark_color: '#73C2A3',
    danger_color: '#8C2D2D',
    warning_color: '#9A5B13',
    success_color: '#166534',
    logo_light: svgToDataUri(`
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">
        <rect x="1" y="1" width="38" height="38" rx="1" fill="#14532D"/>
        <path d="M12 29L20 11L28 29M15.2 22.5H24.8" stroke="#FBF9F4" stroke-width="2.5" stroke-linecap="square" stroke-linejoin="miter" fill="none"/>
      </svg>
    `),
    logo_dark: svgToDataUri(`
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">
        <rect x="1" y="1" width="38" height="38" rx="1" fill="#73C2A3"/>
        <path d="M12 29L20 11L28 29M15.2 22.5H24.8" stroke="#101512" stroke-width="2.5" stroke-linecap="square" stroke-linejoin="miter" fill="none"/>
      </svg>
    `),
  },
  {
    id: 'meridian',
    label: 'Meridian Systems (Cobalt / Cool Slate / Soft)',
    agency_name: 'Meridian Systems',
    product_tagline: 'Engineering Proposals',
    surface_tone: 'slate',
    font_preset: 'plex',
    radius_preset: 'soft',
    accent_color: '#1D4ED8',
    accent_dark_color: '#7AB3FF',
    danger_color: '#B91C1C',
    warning_color: '#9A4307',
    success_color: '#047857',
    logo_light: svgToDataUri(`
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">
        <rect x="1" y="1" width="38" height="38" rx="10" fill="#1D4ED8"/>
        <path d="M10 29V11L20 22L30 11V29" stroke="#FFFFFF" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
      </svg>
    `),
    logo_dark: svgToDataUri(`
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">
        <rect x="1" y="1" width="38" height="38" rx="10" fill="#7AB3FF"/>
        <path d="M10 29V11L20 22L30 11V29" stroke="#0C1220" stroke-width="2.8" stroke-linecap="round" stroke-linejoin="round" fill="none"/>
      </svg>
    `),
  },
  {
    id: 'kestrel',
    label: 'Kestrel Partners (Burgundy / Neutral / Serif)',
    agency_name: 'Kestrel Partners LLP',
    product_tagline: 'Legal Tender Desk',
    surface_tone: 'neutral',
    font_preset: 'serif',
    radius_preset: 'sharp',
    accent_color: '#7F1D3A',
    accent_dark_color: '#E89BAE',
    danger_color: '#991B1B',
    warning_color: '#92400E',
    success_color: '#166534',
    logo_light: svgToDataUri(`
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">
        <rect x="1" y="1" width="38" height="38" rx="1" fill="#7F1D3A"/>
        <path d="M13 10V30M13 20.5L26 10M18 16.5L27 30" stroke="#FFFFFF" stroke-width="2.6" stroke-linecap="square" fill="none"/>
      </svg>
    `),
    logo_dark: svgToDataUri(`
      <svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 40 40" width="40" height="40">
        <rect x="1" y="1" width="38" height="38" rx="1" fill="#E89BAE"/>
        <path d="M13 10V30M13 20.5L26 10M18 16.5L27 30" stroke="#121011" stroke-width="2.6" stroke-linecap="square" fill="none"/>
      </svg>
    `),
  },
];
