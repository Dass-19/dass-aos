---
id: 202611231442
type: skill-spec
status: evergreen
cost: on-demand
name: "modern-web"
description: "Guía de plataforma web moderna (GoogleChrome/modern-web-guidance + Ponytail paso 4): prioriza HTML, CSS y APIs JS nativas Baseline (<dialog>, Popover, @container, :has, View Transitions, Intl, Core Web Vitals) antes de añadir librerías o polyfills."
runtime: agent
applies_when: ["package.json", "*/package.json", "*.html", "*/*.html"]
entrypoint: "instrucciones para el agente (sin comando)"
inputs:
  - name: feature
    type: string
    description: "Componente UI, layout, animación o flujo cliente a diseñar o refactorizar"
    required: false
outputs:
  format: "implementación web usando primitivas nativas Baseline + verificación con live-verify"
created: 2026-11-23
---

<!-- DASS-AOS-GENERATED: no editar; agregados del proyecto en modern-web.local.md -->

# Skill: modern-web

> Alineada con [`GoogleChrome/modern-web-guidance`](https://github.com/GoogleChrome/modern-web-guidance) y el **paso 4 de la Decision Ladder (Ponytail — Primitiva nativa de la plataforma)**: antes de instalar una dependencia de UI o escribir un workaround legacy en JavaScript, usa lo que el navegador ya resuelve de forma nativa, accesible y rápida.

## 1. Tabla de reemplazo directo (Nativo Baseline > Legacy JS)

| Necesidad | Evitar (legacy / librería extra) | Usar nativo (Baseline / Modern Web) |
|---|---|---|
| **Modales y diálogos** | `div` con `z-index`, focus-trap manual y listener de `Escape` | `<dialog>` con `.showModal()`, `::backdrop` y `method="dialog"` |
| **Tooltips, menús y popovers** | Portales JS + cálculo manual de clic fuera | Atributo `popover` + `popovertarget` + CSS Anchor Positioning |
| **Acordeones exclusivos** | Estado JS para cerrar hermanos | `<details name="grupo">` |
| **Diseño adaptable al contenedor** | `ResizeObserver` o `@media` rígidos por viewport | `@container` (`container-type: inline-size`) |
| **Estilos según hijos o estado** | Clases toggled por JS en el padre | Selector `:has()` y `:user-valid` / `:user-invalid` |
| **Animar entrada/salida de `display: none`** | Timers `setTimeout` en JS antes de desmontar | `@starting-style` + `transition-behavior: allow-discrete` |
| **Animar hacia `height: auto`** | Medir `scrollHeight` por JS | `interpolate-size: allow-keywords` o `calc-size(auto, size)` |
| **Transiciones entre vistas/estados** | Wrappers pesados de animación de rutas | `document.startViewTransition()` / `@view-transition { navigation: auto; }` |
| **Clonado profundo, fechas, moneda y rutas** | `lodash.cloneDeep`, `moment.js`, regex manuales de URL | `structuredClone()`, `Intl.*`, `URL` y `URLPattern` |
| **Timeouts y cancelación HTTP** | Wrappers manuales de `setTimeout` + `AbortController` | `fetch(url, { signal: AbortSignal.timeout(5000) })` |

## 2. Core Web Vitals y Rendimiento de serie
- **LCP (Largest Contentful Paint)**: la imagen principal lleva `fetchpriority="high"` y **nunca** `loading="lazy"`; recursos críticos usan `<link rel="preload">` con moderación.
- **CLS (Cumulative Layout Shift)**: toda imagen, video o iframe declara `width` y `height` (o `aspect-ratio`), y los contenedores dinámicos reservan espacio.
- **INP (Interaction to Next Paint)**: evita tareas largas (> 50 ms) en el hilo principal; cede el control con `scheduler.yield()` (o `requestAnimationFrame` / `setTimeout`) y delega cómputo pesado a Web Workers.

## 3. Seguridad y Accesibilidad en cliente
- Semántica nativa primero (`<button>`, `<dialog>`, `<nav>`, `<main>`, `<search>`): te da foco por teclado, anuncios ARIA y manejo de `Escape`/`Enter` sin código extra.
- Sanitiza cualquier HTML dinámico (y usa Trusted Types / CSP estricta cuando el stack lo permita).
- Cuando uses un patrón nativo en lugar de una librería o helper complejo, puedes dejar constancia con `/* ponytail: native <feature> */` o `// ponytail: native <feature>`.

## 4. Extensión con el paquete oficial de Chrome
Si el repositorio tiene frontend web y quieres las guías detalladas de Chrome DevRel instaladas como skills adicionales:
```bash
npx modern-web-guidance@latest install
# o mediante el catálogo de skills:
npx skills add GoogleChrome/modern-web-guidance
```
*(DASS-AOS preserva intacta cualquier skill externa instalada en `.agents/skills/` o `.claude/skills/` que no lleve el marcador `DASS-AOS-GENERATED`).*
