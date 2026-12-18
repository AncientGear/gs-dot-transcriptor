# GS Transcriptor — Sistema de diseño

Fuente única: `web/styles.css` (tema oscuro ciruela/rosa). Todos los valores de
este documento salen de ese archivo; no hay tokens inventados.

## Colors

| Token | Value | Uso | Fuente |
| :-- | :-- | :-- | :-- |
| `--bg` | `#120d12` | Fondo de página (`body`), base del degradado oscuro | `web/styles.css` |
| `--surface` | `#1c1520` | Tarjetas (`.card`), panel (`.panel`), `#captions`, `.settings`, `body.pip` | `web/styles.css` |
| `--surface-2` | `#261c2b` | Controles: `select`, `.btn`, `.chip`, `.meter`, `.tab[aria-selected]`, hover de `.icon`/`.model` | `web/styles.css` |
| `--line` | `#3a2b40` | Bordes y separadores (`.card`, `.topbar`, `.columns`) | `web/styles.css` |
| `--text` | `#f3e9f1` | Texto principal, títulos, texto de líneas finales | `web/styles.css` |
| `--muted` | `#b39cb0` | Texto secundario, etiquetas, iconos, hints, estados | `web/styles.css` |
| `--accent` | `#f095c8` | Acento principal: `.dot`, foco, botón play, línea traducida final, enlaces de cuenta | `web/styles.css` |
| `--accent-2` | `#d7a0b8` | Inicio del degradado del medidor, texto traducido en curso (`#lines-dst .text`) | `web/styles.css` |
| `--ok` | `#7fd6a4` | Estado listo (`.chip[data-status="ready"]`, `.state[data-connected="true"]`) | `web/styles.css` |
| `--warn` | `#f2c66d` | Estado pausado (`.live[data-state="paused"]`), chip por defecto, aviso de cuentas | `web/styles.css` |
| `--bad` | `#ff7a90` | Error (chip, `.auth`, `.settings-error`), botón stop, línea fallida, punto escuchando | `web/styles.css` |

Valores literales de color (sin token, también en `web/styles.css`):

| Valor | Uso | Fuente |
| :-- | :-- | :-- |
| `#2a1630` | Parada inicial del `radial-gradient` de `body` (10% -10%) | `web/styles.css` |
| `#1a1218` | Tinta sobre el acento: texto de `.btn.play` | `web/styles.css` |
| `rgb(0 0 0 / .55)` | Sombra de `#captions` | `web/styles.css` |

## Typography

| Rol | Valor | Fuente |
| :-- | :-- | :-- |
| Familia | `system-ui, -apple-system, "Segoe UI", Roboto, sans-serif` | `web/styles.css` (`:root`) |
| Botón de marca (`h1` en `.brand`) | `1.15rem`, `letter-spacing: .02em` | `web/styles.css` |
| Título de tarjeta / texto de líneas | `1.05rem` | `web/styles.css` |
| Título de panel / ajustes | `.95rem` (en `body.shell`: `.85rem`) | `web/styles.css` |
| Estado / aviso / nombre de cuenta | `.9rem` | `web/styles.css` |
| Leyenda, campo, opción, chip | `.85rem` / `.8rem` | `web/styles.css` |
| Encabezados de columna y grupos | `.75rem`, `text-transform: uppercase`, `letter-spacing: .08em` | `web/styles.css` |
| Etiquetas y metadatos pequeños | `.7rem` | `web/styles.css` |
| Código de idioma (`.lines .lang`) | `.65rem` | `web/styles.css` |
| Código de dispositivo | `.85rem`, `letter-spacing: .12em` | `web/styles.css` |
| Interlineado de líneas | `1.45` | `web/styles.css` |
| Interlineado de avisos | `1.35` | `web/styles.css` |
| Pesos | `400` normal, `600` en `.btn.play` y `.settings-current strong` | `web/styles.css` |

## Spacing

No hay custom properties de espaciado; la escala observada en `web/styles.css`:

| Paso | Valor | Dónde aparece | Fuente |
| :-- | :-- | :-- | :-- |
| 1 | `.25rem` | Separación entre iconos de `.panel-actions`, gap de `.tabs` | `web/styles.css` |
| 2 | `.5rem` | Gaps de `.topbar`, `.engines`, `.account-actions`, `.settings-head` | `web/styles.css` |
| 3 | `.75rem` | Gap de `.brand`, `.option`, `.langs`, padding de `.account-flow` | `web/styles.css` |
| 4 | `1rem` | Padding de `.layout`, `.topbar`, `.panel-head`, `.lines` | `web/styles.css` |
| 5 | `1.25rem` | Gap vertical de `.card` | `web/styles.css` |
| 6 | `1.5rem` | Padding de `.card`, lateral de `.topbar` | `web/styles.css` |
| 7 | `2rem` | Padding vertical de `.layout` | `web/styles.css` |

Otros valores usados: `.1rem`–`.65rem` en padding/gap de controles compactos,
`.9rem` y `1.1rem` en `.option` y `.btn`, y anchos de dock:

| Token | Value | Uso | Fuente |
| :-- | :-- | :-- | :-- |
| `--dock-w` | `min(58vw, 880px)` | Ancho de `#captions` en pantallas anchas | `web/styles.css` |
| `--dock-h` | `46dvh` | Alto de `#captions` en pantallas angostas | `web/styles.css` |

## Radius

| Token / Valor | Value | Uso | Fuente |
| :-- | :-- | :-- | :-- |
| `--radius` | `14px` | `.card`, `#captions` | `web/styles.css` |
| radio de control | `10px` | `.option`, `.btn`, `.account` | `web/styles.css` |
| radio compacto | `8px` | `select`, `.auth`, `.tab`, `.icon`, `.model`, `.accounts-note` | `web/styles.css` |
| radio de etiqueta | `4px` | `.tag` | `web/styles.css` |
| píldora | `999px` | `.chip`, `.meter`, `.state` | `web/styles.css` |
| círculo | `50%` | `.dot`, `.live`, `.swap` | `web/styles.css` |

## Shadows

| Elemento | Valor | Uso | Fuente |
| :-- | :-- | :-- | :-- |
| `.dot` | `0 0 12px var(--accent), 0 0 30px color-mix(in oklab, var(--accent) 50%, transparent)` | Halo del punto rosa de marca | `web/styles.css` |
| `#captions` | `0 20px 60px rgb(0 0 0 / .55)` | Elevación del panel de subtítulos | `web/styles.css` |

## Motion

| Token / Elemento | Valor | Uso | Fuente |
| :-- | :-- | :-- | :-- |
| `.meter-fill` | `transition: inline-size 90ms linear` | Cambio del nivel de audio | `web/styles.css` |
| `@keyframes pulse` | `50% { opacity: .35 }` | Latido del punto de escucha | `web/styles.css` |
| `.live[data-state="listening"]` | `animation: pulse 1.2s ease-in-out infinite` | Indicador de escucha activa | `web/styles.css` |
| `prefers-reduced-motion: reduce` | `animation: none` en `.live[data-state="listening"]` | Sin movimiento con preferencia reducida | `web/styles.css` |

## Components

- **Foco**: `:focus-visible { outline: 2px solid var(--accent); outline-offset: 2px; }` en todo control (`web/styles.css`).
- **Topbar y marca**: `.topbar` flex con borde inferior `--line`; `.brand` con `h1` (`1.15rem`) + `small` en `--muted`; `.dot` de 14 px rosa con halo y `box-shadow`; `.engines` lista de `.chip` en píldora (`--surface-2`, `--muted`) con punto de estado `--warn` por defecto, `--ok` en `ready`, `--bad` en `error` (`web/styles.css`).
- **Card**: `min(560px, 100%)`, `--surface`, borde `--line`, radio `--radius`, padding `1.5rem`, gap `1.25rem` (`web/styles.css`).
- **Opciones de fuente**: `.sources`/`.option` como label con borde `--line`, radio `10px`, padding `.75rem .9rem`; seleccionada con borde `--accent` y fondo `color-mix(in oklab, var(--accent) 8%, transparent)`; deshabilitada con `opacity: .6` (`web/styles.css`).
- **Selector de idiomas**: `.langs` grid `1fr auto 1fr`, `select` en `--surface-2` con radio `8px`, botón `.swap` circular de `2.4rem` (`web/styles.css`).
- **Transporte y botones**: `.btn` en `--surface-2` con borde `--line`, radio `10px`, padding `.65rem 1.1rem`; `.btn.play` con fondo y borde `--accent` y texto `#1a1218` en peso `600`; `.btn.stop` con borde `--bad`; `.btn.ghost` transparente; `.btn:disabled` con `opacity: .4`; `.btn.play.loading::after` muestra «cargando modelo» en `.7rem` `--muted` (`web/styles.css`).
- **Medidor y estado**: `.meter` pista de 6 px `--surface-2` en píldora; `.meter-fill` con degradado `90deg, --accent-2, --accent` y transición de 90 ms; `.status` en `--muted` `.9rem` con `min-block-size: 1.3em` (`web/styles.css`).
- **Aviso de autenticación**: `.auth` con borde `--bad`, borde inicial de 4 px, radio `8px`, fondo `color-mix(in oklab, var(--bad) 12%, var(--surface))` (`web/styles.css`).
- **Panel de subtítulos**: `#captions` como popover no modal acoplado a la derecha (`--dock-w`) o abajo en pantallas ≤ 1100 px (`--dock-h`); fondo `color-mix(in oklab, var(--surface) 94%, transparent)`, borde `--line`, radio `--radius`, sombra de elevación; reserva espacio en `.layout` mientras está abierto (`web/styles.css`).
- **Columnas**: `.columns` grid 1fr 1fr con separador `--line`; en ≤ 640 px pasa a dos filas; `h3` uppercase `.75rem` `--muted`; `.tag` en píldora rectangular `4px` sobre `--surface-2` (`web/styles.css`).
- **Líneas de transcripción/traducción**: `.lines` en grid con gap `.6rem`, `1.05rem`, interlineado `1.45`; `.lang` `.65rem` `--muted`; original atenuado al `82%`; traducción en `--accent-2` y última línea en `--accent`; estados `.pending` («traduciendo…» en itálica `--muted`), `.same` (itálica), `.failed` (`--bad` `.85rem`), `.partial` (cola volátil atenuada e itálica, cabecera al 60%), `.provisional` (texto al 85%) (`web/styles.css`).
- **Ajustes**: `.settings` overlay absoluto sobre `--surface` con cabecera, `.tabs`/`.tab` (`aria-selected="true"` en `--surface-2` con borde `--line`), `.pane`, búsqueda de modelos (`--surface-2`, borde `--line`, radio `8px`), `.model-list` con títulos sticky `.7rem` uppercase `.08em` y `.model-list.busy` con `opacity: .6`; `.model` fila con radio `8px` y hover `--surface-2`; `.settings-error` en `--bad` `.8rem` (`web/styles.css`).
- **Cuentas**: `.accounts-note` con borde `--warn`, borde inicial de 4 px, radio `8px` y fondo `color-mix(in oklab, var(--warn) 10%, var(--surface))`; `.account` tarjeta con borde `--line`, radio `10px` y fondo `color-mix(in oklab, var(--surface-2) 45%, transparent)`; `.state` en píldora `--surface-2`/`--muted`, `--ok` cuando `data-connected="true"`; `.account-flow` con separador punteado `--line`; `.account-cancel` debajo del flujo y atenuado al deshabilitarse (`web/styles.css`).
- **Utilidad**: `.sr-only` con `clip-path: inset(50%)` y 1×1 px para texto solo de lectores de pantalla (`web/styles.css`).
- **Shell de escritorio (`body.shell`)**: oculta `.topbar`, `.layout` y `#captions`; `.panel` ocupa `100dvh`; `.panel-head` es la zona de arrastre (`-webkit-app-region: drag`) con controles `no-drag`; controles en `.head-controls` con `order: 3` y ancho completo; tamaños compactos de iconos (`1.75rem`), columnas y líneas (`web/styles.css`).
- **Responsive**: `@media (max-width: 1100px)` acopla `#captions` abajo; `@media (max-width: 640px)` apila columnas y oculta `.engines` (`web/styles.css`).
