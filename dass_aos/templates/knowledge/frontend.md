# Frontend Standards (stack-agnostic + Chrome Modern Web Guidance)

> Customise concrete UI libraries and state solutions in project-specific notes.

## Core principles
- Prefer pure, predictable UI pieces; isolate side-effects.
- Accessibility is mandatory (semantic structure, keyboard, screen-reader support).
- No secrets or long-lived privileged tokens in client-side bundles.

## Native Web Platform First (Ponytail Step 4 · Baseline / Chrome Modern Web Guidance)
Before adding client-side JS libraries, polyfills, or legacy wrappers, prefer native Baseline Web Platform features:
- **Modals, Drawers & Overlays**: native `<dialog>` (`showModal()`, `::backdrop`, `closedby`) and `popover` (`popovertarget`) instead of custom focus-trap/portal libraries.
- **Layout & Responsive Components**: CSS Grid/Subgrid, `@container` (Container Queries), `:has()`, CSS Nesting, and CSS Anchor Positioning instead of JS `resize` listeners or positioning scripts.
- **Transitions & Animations**: View Transitions API (`document.startViewTransition` / `@view-transition`), `@starting-style`, `interpolate-size: allow-keywords`, and Scroll-Driven Animations (`animation-timeline: scroll()`) instead of heavy JS animation engines.
- **Forms & Inputs**: `<datalist>`, `<search>`, `field-sizing: content`, `:user-valid` / `:user-invalid`, and native `FormData` validation.
- **JavaScript & Data**: `structuredClone()`, `Intl.*` (`DateTimeFormat`, `NumberFormat`, `RelativeTimeFormat`), `URL` / `URLPattern`, `Object.groupBy()`, `Promise.withResolvers()`, and native `fetch()` with `AbortSignal.timeout()`.
- **Core Web Vitals (LCP, INP, CLS)**: `fetchpriority="high"` on LCP image (never `loading="lazy"` above the fold), explicit `width`/`height` or `aspect-ratio`, and `scheduler.yield()` (or chunked tasks) to keep INP < 200ms.

## Contracts
- Consume only the HTTP contracts defined under `.aos/contracts/http/`.
- Prefer generated clients (see `aos generate-client`) over hand-written API calls.

## Security on the client
- Sanitize any user-generated content before rendering (and enable Trusted Types where supported).
- Apply the strongest practical Content-Security-Policy (CSP).
- Prefer secure, `httpOnly`, `SameSite` cookies for credentials when the threat model includes XSS.
