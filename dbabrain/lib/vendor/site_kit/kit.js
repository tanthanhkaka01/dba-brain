// Site kit 1.19.2: the shared behaviour of a family of static sites (and, from 1.2.0, of app pages: the k-app frame).
// Load it in <head> WITHOUT defer or async: it sets the light/dark theme before the page paints,
// then wires the page up once the document is parsed. Its own network request (1.14.0) is the site's version file,
// on a page the build marked <html data-k-build data-k-version-source>; the only other one it can cause is a
// youtube-nocookie.com player, created when a visitor presses a video's poster (data-video). The theme choice stays
// in this browser's localStorage under "theme".
(() => {
    'use strict';
    const root = document.documentElement;
    root.classList.add('k-js');

    const KEY = 'theme';
    const media = window.matchMedia ? matchMedia('(prefers-color-scheme: dark)') : null;
    const stored = () => {
        try { const value = localStorage.getItem(KEY); return value === 'light' || value === 'dark' ? value : null; } catch (e) { return null; }
    };
    const system = () => (media && media.matches ? 'dark' : 'light');
    const effective = () => root.getAttribute('data-theme') || system();
    // The visitor's choice if they made one, else the system's; the CSS alone follows the system
    // when scripts do not run. A page with one theme only says so on <html data-theme-lock="light|dark"> (1.3.0: an
    // app whose own styles are not made for the other one); its switches are hidden.
    const LOCK = ['light', 'dark'].includes(root.getAttribute('data-theme-lock')) ? root.getAttribute('data-theme-lock') : null;
    root.setAttribute('data-theme', LOCK || stored() || system());
    // The kit's own version (independent of the page's): on <html data-kit-version>, and written into every element
    // marked data-k-kit-version (e.g. the app frame's menu foot), so a page always shows which kit it runs on.
    const KIT_VERSION = '1.19.2';
    root.setAttribute('data-kit-version', KIT_VERSION);
    // The app frame's side menu folded to its icons (k-app, 1.2.0): set before the page paints.
    try { if (localStorage.getItem('k-side') === 'folded') root.setAttribute('data-k-side', 'folded'); } catch (e) { /* not kept */ }

    // The icon sprite sits next to this file: kit/icons/sprite.svg. 1.17.4: a kit.js inlined into its page (a <script>
    // with no src - DBA Brain's report pages, one file that fetches nothing) has no file to sit next to: it draws an
    // icon from the page's own <symbol id="name"> (#name) and loads no library; new URL() on an empty src threw.
    const script = document.currentScript;
    const INLINE = !!script && !script.src;
    // 1.11.0: scripts/build.py fills SPRITE_STAMP with the sprite's content stamp (?v=<hash>), the address the pages use too,
    // so an icon drawn here never comes from a sprite the browser kept from before.
    const SPRITE_STAMP = '';
    const SPRITE = INLINE ? '' : (script ? new URL('icons/sprite.svg', script.src).pathname : '/kit/icons/sprite.svg') + SPRITE_STAMP;
    // 1.14.0: the same address for a page's own script that draws an icon (<use href="${root.dataset.kSprite}#x">), so it
    // never names the sprite without its stamp.
    root.setAttribute('data-k-sprite', SPRITE);

    // 1.16.0: the libraries an app page loads only when it needs them, served from kit/lib/ beside this file (the owner,
    // 2026-12-08: every page on the kit; nothing from another host - ops and petweb took them from cdn.jsdelivr.net before).
    // kitLoad(name) resolves once the library's global is set: 'ag-grid' (agGrid and AG_GRID_LOCALE_VN), 'xlsx' (XLSX),
    // 'gridstack' (GridStack and its stylesheet), 'echarts' (echarts; 1.17.5). A site built here takes kit/lib/ with "kit_lib": true in its site.json;
    // scripts/build.py fills LIB_STAMPS with each file's content stamp, as SPRITE_STAMP.
    const LIB_STAMPS = {};
    const LIB = INLINE ? '' : script ? new URL('lib/', script.src).pathname : '/kit/lib/';
    const LIBS = {
        'ag-grid': { files: ['ag-grid/ag-grid-community.min.js', 'ag-grid/ag-grid-locale-vn.js'], ready: () => window.agGrid && window.AG_GRID_LOCALE_VN },
        xlsx: { files: ['xlsx/xlsx.full.min.js'], ready: () => window.XLSX },
        gridstack: { files: ['gridstack/gridstack.min.css', 'gridstack/gridstack-all.js'], ready: () => window.GridStack },
        // 1.17.5: Apache ECharts 5.6.0 (Apache-2.0), drawn in the kit's look by kitChart below.
        echarts: { files: ['echarts/echarts.min.js'], ready: () => window.echarts },
    };
    const loading = {};
    const fileIn = (rel) => new Promise((resolve, reject) => {
        const url = LIB + rel + (LIB_STAMPS[rel] || '');
        const css = rel.endsWith('.css');
        const el = document.createElement(css ? 'link' : 'script');
        if (css) { el.rel = 'stylesheet'; el.href = url; } else { el.src = url; el.async = false; }  // scripts run in order
        el.onload = () => resolve();
        el.onerror = () => { el.remove(); reject(new Error('kit: could not load ' + url)); };
        document.head.append(el);
    });
    window.kitLoad = (name) => {
        const lib = LIBS[name];
        if (!lib) return Promise.reject(new Error('kit: no library ' + name));
        if (lib.ready()) return Promise.resolve();
        if (!loading[name]) {
            loading[name] = Promise.all(lib.files.map(fileIn)).then(() => {
                if (!lib.ready()) throw new Error('kit: ' + name + ' loaded but did not start');
            }).catch((err) => { delete loading[name]; throw err; });  // a later call tries again
        }
        return loading[name];
    };
    // AG Grid's Quartz theme on the kit's tokens, so a table follows light and dark with the page (ops 1.8.0's, made common).
    // After kitLoad('ag-grid'); params override any default. AG Grid writes its styles in <style> elements: the page's CSP
    // needs style-src 'unsafe-inline'.
    window.kitGridTheme = (params) => window.agGrid.themeQuartz.withParams(Object.assign({
        accentColor: 'var(--k-accent)',
        backgroundColor: 'var(--k-surface)',
        foregroundColor: 'var(--k-text)',
        borderColor: 'var(--k-line)',
        browserColorScheme: 'inherit',
        fontFamily: 'inherit',
        fontSize: 13,
        headerFontSize: 12,
        headerFontWeight: 600,
        headerBackgroundColor: 'var(--k-surface-2)',
        headerTextColor: 'var(--k-ink)',
        columnBorder: true,
        spacing: 5,
        wrapperBorderRadius: 'var(--k-radius-sm)',
    }, params || {}));
    // 1.17.5: charts (petweb's reports, the owner 2026-12-09: "mẫu báo cáo đẹp, rõ ràng, dễ nhìn"). After
    // kitLoad('echarts') (Apache ECharts 5.6.0, lib/echarts/), kitChart(el, option) draws option in the kit's look and
    // returns the chart: SVG (sharp in print), the series in a fixed order of eight hues checked for colour-blind readers
    // (worst neighbouring pair ΔE 11.8 light / 10.1 dark, each mode its own steps), text, axes, grid and tooltip on the
    // kit's tokens. It draws again when the theme changes and follows the element's size; a second call on the same
    // element replaces its option. kitChartColors() gives the hues of the theme in force, and ok / warn / bad (the
    // status colours, never a series').
    const CHART_HUES = {
        light: ['#257de0', '#f47230', '#00b894', '#f2a600', '#ee7fac', '#008a17', '#6a4ce2', '#ec4647'],
        dark: ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef', '#eb6263'],
    };
    const token = (name) => getComputedStyle(root).getPropertyValue(name).trim();
    window.kitChartColors = () => ({
        series: CHART_HUES[effective() === 'dark' ? 'dark' : 'light'].slice(),
        ok: token('--k-ok'), warn: token('--k-warn'), bad: token('--k-bad'),
        text: token('--k-text'), muted: token('--k-muted'), line: token('--k-line'), surface: token('--k-surface'),
    });
    const chartTheme = () => {
        const c = window.kitChartColors();
        const font = token('--k-font-sans') || 'sans-serif';
        const axis = {
            axisLine: { show: true, lineStyle: { color: token('--k-line-strong') || c.line } },
            axisTick: { show: false },
            axisLabel: { color: c.muted, fontSize: 11 },
            splitLine: { show: true, lineStyle: { color: c.line } },
            nameTextStyle: { color: c.muted },
        };
        return {
            color: c.series,
            backgroundColor: 'transparent',
            textStyle: { fontFamily: font, color: c.text },
            title: { textStyle: { color: token('--k-ink'), fontWeight: 600, fontSize: 14 }, subtextStyle: { color: c.muted } },
            legend: { textStyle: { color: c.text }, icon: 'roundRect', itemWidth: 12, itemHeight: 8 },
            tooltip: {
                backgroundColor: c.surface, borderColor: c.line, borderWidth: 1, textStyle: { color: c.text, fontSize: 12 },
                extraCssText: 'box-shadow: var(--k-shadow); border-radius: var(--k-radius-sm);',
            },
            categoryAxis: Object.assign({}, axis, { splitLine: { show: false } }),
            valueAxis: Object.assign({}, axis, { axisLine: { show: false } }),
            timeAxis: Object.assign({}, axis, { splitLine: { show: false } }),
            line: { lineStyle: { width: 2 }, symbol: 'circle', symbolSize: 8, showSymbol: false },
            bar: { itemStyle: { borderRadius: [4, 4, 0, 0] }, barMaxWidth: 28 },
            pie: { itemStyle: { borderColor: c.surface, borderWidth: 2 } },
            visualMap: { textStyle: { color: c.muted } },
        };
    };
    const charts = new Map();  // element → { chart, option, watch }
    window.kitChart = (el, option) => {
        if (!window.echarts) throw new Error('kit: kitChart before kitLoad(\'echarts\')');
        for (const [old, gone] of charts) {  // a chart whose element left the page (a page drawn again) let go
            if (old.isConnected) continue;
            gone.chart.dispose();
            if (gone.watch) gone.watch.disconnect();
            charts.delete(old);
        }
        let entry = charts.get(el);
        if (!entry) {
            const chart = window.echarts.init(el, chartTheme(), { renderer: 'svg' });
            const watch = window.ResizeObserver ? new ResizeObserver(() => { if (el.isConnected) chart.resize(); }) : null;
            if (watch) watch.observe(el);
            entry = { chart, option, watch };
            charts.set(el, entry);
        }
        entry.option = option;
        entry.chart.setOption(option, true);
        return entry.chart;
    };
    // The theme changed: each chart still on the page drawn again in it; one taken off the page let go.
    new MutationObserver(() => {
        for (const [el, entry] of charts) {
            entry.chart.dispose();
            if (!el.isConnected) { if (entry.watch) entry.watch.disconnect(); charts.delete(el); continue; }
            entry.chart = window.echarts.init(el, chartTheme(), { renderer: 'svg' });
            entry.chart.setOption(entry.option, true);
        }
    }).observe(root, { attributes: true, attributeFilter: ['data-theme'] });
    const SVG = 'http://www.w3.org/2000/svg';
    const icon = (name) => {
        const svg = document.createElementNS(SVG, 'svg');
        svg.setAttribute('class', 'k-icon');
        svg.setAttribute('aria-hidden', 'true');
        const use = document.createElementNS(SVG, 'use');
        use.setAttribute('href', SPRITE + '#' + name);
        svg.append(use);
        return svg;
    };

    const init = () => {
        document.querySelectorAll('[data-k-kit-version]').forEach((el) => { el.textContent = 'kit ' + KIT_VERSION; });
        // Light / dark switch.
        const toggles = [...document.querySelectorAll('[data-theme-toggle]')];
        const showTheme = () => {
            const dark = effective() === 'dark';
            toggles.forEach((button) => {
                button.setAttribute('aria-pressed', String(dark));
                button.setAttribute('aria-label', dark ? 'Switch to light mode' : 'Switch to dark mode');
            });
        };
        toggles.forEach((button) => button.addEventListener('click', () => {
            const next = effective() === 'dark' ? 'light' : 'dark';
            root.setAttribute('data-theme', next);
            try { localStorage.setItem(KEY, next); } catch (e) { /* private window: not kept */ }
            showTheme();
        }));
        if (media && media.addEventListener) media.addEventListener('change', () => { if (!stored() && !LOCK) { root.setAttribute('data-theme', system()); showTheme(); } });
        showTheme();

        // Menus are <details>, so they open without scripts; here they also close on a click
        // outside, on Escape, and once a link inside is followed. One open at a time.
        const menus = [...document.querySelectorAll('details.k-menu, details.k-dropdown')];
        const closeAll = (except) => menus.forEach((menu) => { if (menu !== except) menu.open = false; });
        menus.forEach((menu) => {
            menu.addEventListener('toggle', () => { if (menu.open) closeAll(menu); });
            menu.querySelectorAll('a').forEach((link) => link.addEventListener('click', () => { menu.open = false; }));
        });
        document.addEventListener('click', (event) => { menus.forEach((menu) => { if (menu.open && !menu.contains(event.target)) menu.open = false; }); });
        document.addEventListener('keydown', (event) => {
            if (event.key !== 'Escape') return;
            const open = menus.find((menu) => menu.open);
            if (open) { open.open = false; open.querySelector('summary').focus(); }
        });

        // The header marks the section being read: the last one begun in the top 40% of the screen.
        const spyLinks = [...document.querySelectorAll('.k-nav a[href^="#"], .k-menu__links a[href^="#"], .k-subnav a[href^="#"]')]
            .filter((link) => link.hash.length > 1 && document.getElementById(link.hash.slice(1)));
        if (spyLinks.length) {
            const ids = [...new Set(spyLinks.map((link) => link.hash.slice(1)))];
            const sections = ids.map((id) => document.getElementById(id));
            const mark = () => {
                let current = null;
                sections.forEach((section) => { if (section.getBoundingClientRect().top < innerHeight * 0.4) current = section.id; });
                if (innerHeight + scrollY >= root.scrollHeight - 2) current = ids[ids.length - 1];
                spyLinks.forEach((link) => link.classList.toggle('is-active', link.hash.slice(1) === current));
            };
            addEventListener('scroll', mark, { passive: true });
            mark();
        }

        // Blocks fade in as they reach the screen (CSS skips this with reduced motion).
        const reveal = [...document.querySelectorAll('.k-reveal, .k-reveal-group')];
        if ('IntersectionObserver' in window) {
            const observer = new IntersectionObserver((entries) => entries.forEach((entry) => {
                if (entry.isIntersecting) { entry.target.classList.add('is-visible'); observer.unobserve(entry.target); }
            }), { rootMargin: '0px 0px -8% 0px', threshold: 0.08 });
            reveal.forEach((el) => observer.observe(el));
        } else {
            reveal.forEach((el) => el.classList.add('is-visible'));
        }

        // Copy buttons: data-copy="#id" copies that element's text.
        document.querySelectorAll('[data-copy]').forEach((button) => button.addEventListener('click', async () => {
            const target = document.querySelector(button.dataset.copy);
            if (!target) return;
            const text = target.textContent.trim();
            try {
                await navigator.clipboard.writeText(text);
            } catch (e) {
                const area = Object.assign(document.createElement('textarea'), { value: text });
                area.setAttribute('readonly', '');
                area.className = 'k-sr-only';
                document.body.append(area);
                area.select();
                try { document.execCommand('copy'); } catch (err) { /* nothing more to try */ }
                area.remove();
            }
            button.classList.add('is-copied');
            const label = button.getAttribute('aria-label');
            button.setAttribute('aria-label', 'Copied');
            setTimeout(() => { button.classList.remove('is-copied'); if (label) button.setAttribute('aria-label', label); }, 1600);
        }));

        // Screenshot viewer: <a href="big.jpg" data-lightbox><img alt="..."></a>. Without scripts
        // the link opens the image itself.
        let viewer = null;
        const openViewer = (link) => {
            if (!viewer) {
                viewer = document.createElement('dialog');
                viewer.className = 'k-lightbox';
                viewer.setAttribute('aria-label', 'Image');
                const close = document.createElement('button');
                close.type = 'button';
                close.className = 'k-icon-btn k-lightbox__close';
                close.setAttribute('aria-label', 'Close');
                close.append(icon('x'));
                close.addEventListener('click', () => viewer.close());
                const figure = document.createElement('figure');
                figure.append(document.createElement('img'), document.createElement('figcaption'));
                viewer.append(close, figure);
                viewer.addEventListener('click', (event) => { if (event.target === viewer) viewer.close(); });
                document.body.append(viewer);
            }
            const thumb = link.querySelector('img');
            const caption = link.closest('figure') && link.closest('figure').querySelector('figcaption');
            const img = viewer.querySelector('img');
            img.src = link.href;
            // A drawn picture (an inline <svg>) has no <img> to borrow from: the link's own label says it (1.4.0).
            img.alt = thumb ? thumb.alt : (link.getAttribute('aria-label') || '');
            viewer.querySelector('figcaption').textContent = caption ? caption.textContent.trim() : '';
            viewer.showModal();
        };
        document.querySelectorAll('a[data-lightbox]').forEach((link) => link.addEventListener('click', (event) => {
            if (typeof HTMLDialogElement !== 'function') return;
            event.preventDefault();
            openViewer(link);
        }));

        // Dialogs (1.4.0): <a href="/page/#part" data-dialog="#id"> opens <dialog class="k-dialog" id="id"> as a modal,
        // so a long text can stay one button on the page. [data-dialog-close], Escape and a click on the dimmed page
        // close it, and the focus goes back to the link. Without scripts, or without <dialog>, the link is followed:
        // the same text has to live at its href too (a site partial used in both places keeps them one text).
        document.querySelectorAll('[data-dialog]').forEach((opener) => opener.addEventListener('click', (event) => {
            const dialog = document.querySelector(opener.dataset.dialog);
            if (!dialog || typeof dialog.showModal !== 'function') return;
            event.preventDefault();
            dialog.showModal();
            dialog.addEventListener('close', () => opener.focus(), { once: true });
        }));
        document.querySelectorAll('dialog.k-dialog').forEach((dialog) => {
            dialog.querySelectorAll('[data-dialog-close]').forEach((button) => button.addEventListener('click', () => dialog.close()));
            // The dialog itself has no padding (its __inner has), so a click whose target is the dialog fell on the backdrop.
            dialog.addEventListener('click', (event) => { if (event.target === dialog) dialog.close(); });
        });

        // Video posters: <a class="k-video__poster" href="https://www.youtube.com/watch?v=ID" data-video="ID">.
        // Nothing is loaded from YouTube until the poster is pressed; then a youtube-nocookie player
        // replaces it. Without scripts the link opens the video on YouTube.
        document.querySelectorAll('[data-video]').forEach((poster) => poster.addEventListener('click', (event) => {
            const id = poster.dataset.video || '';
            if (!/^[A-Za-z0-9_-]{11}$/.test(id)) return;
            event.preventDefault();
            const frame = document.createElement('iframe');
            frame.className = 'k-video__frame';
            frame.src = 'https://www.youtube-nocookie.com/embed/' + id + '?autoplay=1&rel=0&playsinline=1';
            frame.title = poster.dataset.videoTitle || poster.getAttribute('aria-label') || 'Video';
            frame.allow = 'autoplay; encrypted-media; picture-in-picture; fullscreen';
            frame.allowFullscreen = true;
            frame.referrerPolicy = 'strict-origin-when-cross-origin';
            poster.replaceWith(frame);
            frame.focus();
        }));

        // Back to top, once the first screen is scrolled past.
        const up = document.querySelector('[data-to-top]');
        if (up) {
            const place = () => up.classList.toggle('is-shown', scrollY > 900);
            addEventListener('scroll', place, { passive: true });
            up.addEventListener('click', () => scrollTo({ top: 0 }));
            place();
        }

        // Print and picture (1.18.0). The owner, 2026-12-11, on dbabrain's report pages: a button on every page to save it
        // as a PDF or a picture, as dbabrain's engine viewer has. [data-k-print] prints: kit.css keeps the page's own colours
        // (print-color-adjust), and while the dialog is open the page is light, put back after. A <details> prints as the
        // reader left it (1.19.2; the owner, 2026-12-11, on dbabrain's restore page: "đã hide rồi, nhưng lúc print lại print
        // hết" - what was folded on the screen came out on paper; 1.18.0 opened every one). [data-k-capture] saves the page as a PNG, drawn by the browser
        // itself: the page cloned into an SVG <foreignObject> in a data: URL (a blob: URL taints the canvas in Chromium),
        // which works for a page that carries its own styles and fonts - the kit's report pages do. A canvas in the page
        // (a chart) is copied as its picture. A canvas has at most ~32,000 px a side: a longer page is taken from its top,
        // and the file's name says how much. Its value, if any, is the file's name; else the page's title.
        const restoreAfterPrint = [];
        addEventListener('beforeprint', () => {
            if (root.getAttribute('data-theme') !== 'light') {
                const theme = root.getAttribute('data-theme');
                root.setAttribute('data-theme', 'light');
                restoreAfterPrint.push(() => root.setAttribute('data-theme', theme));
            }
        });
        addEventListener('afterprint', () => { while (restoreAfterPrint.length) restoreAfterPrint.pop()(); });
        document.querySelectorAll('[data-k-print]').forEach((button) => button.addEventListener('click', () => print()));

        const CAPTURE_SIDE = 32000;
        const capture = async (button) => {
            const width = Math.max(root.scrollWidth, root.clientWidth);
            const full = Math.max(root.scrollHeight, document.body ? document.body.scrollHeight : 0);
            const height = Math.min(full, CAPTURE_SIDE);
            const scale = Math.max(1, Math.min(window.devicePixelRatio || 1, 2, CAPTURE_SIDE / height, CAPTURE_SIDE / width));
            const clone = root.cloneNode(true);
            clone.querySelectorAll('script, [data-k-capture-skip]').forEach((node) => node.remove());
            const canvases = [...document.querySelectorAll('canvas')];
            [...clone.querySelectorAll('canvas')].forEach((copy, index) => {
                const source = canvases[index];
                if (!source) return;
                try {
                    const picture = document.createElement('img');
                    picture.src = source.toDataURL('image/png');
                    picture.setAttribute('style', source.getAttribute('style') || '');
                    picture.width = source.clientWidth || source.width;
                    picture.height = source.clientHeight || source.height;
                    if (source.className) picture.className = source.className;
                    copy.replaceWith(picture);
                } catch (e) { /* a canvas the page cannot read stays blank */ }
            });
            clone.style.width = width + 'px';
            const xml = new XMLSerializer().serializeToString(clone);
            const svg = '<svg xmlns="http://www.w3.org/2000/svg" width="' + width + '" height="' + height + '">'
                + '<foreignObject x="0" y="0" width="100%" height="100%">' + xml + '</foreignObject></svg>';
            const image = new Image();
            image.src = 'data:image/svg+xml;charset=utf-8,' + encodeURIComponent(svg);
            await image.decode();
            const canvas = document.createElement('canvas');
            canvas.width = Math.round(width * scale);
            canvas.height = Math.round(height * scale);
            const context = canvas.getContext('2d');
            context.scale(scale, scale);
            const paper = getComputedStyle(document.body || root).backgroundColor;
            context.fillStyle = paper && paper !== 'rgba(0, 0, 0, 0)' && paper !== 'transparent' ? paper : '#ffffff';
            context.fillRect(0, 0, width, height);
            context.drawImage(image, 0, 0);
            const blob = await new Promise((done) => canvas.toBlob(done, 'image/png'));
            if (!blob) throw new Error('the browser gave no picture');
            // The reader's own clock, as the page's times are read: a UTC stamp named the file hours off the page.
            const now = new Date();
            const two = (value) => String(value).padStart(2, '0');
            const stamp = now.getFullYear() + two(now.getMonth() + 1) + two(now.getDate()) + '_' + two(now.getHours()) + two(now.getMinutes());
            const name = (button.getAttribute('data-k-capture') || document.title || 'page').trim()
                .replace(/[^\w.-]+/g, '_').replace(/^_+|_+$/g, '') || 'page';
            const link = document.createElement('a');
            link.href = URL.createObjectURL(blob);
            link.download = name + '_' + stamp + (height < full ? '_top-' + height + '-of-' + full + 'px' : '') + '.png';
            document.body.append(link);
            link.click();
            link.remove();
            setTimeout(() => URL.revokeObjectURL(link.href), 60000);
        };
        document.querySelectorAll('[data-k-capture]').forEach((button) => button.addEventListener('click', async () => {
            if (button.disabled) return;
            button.disabled = true;
            button.setAttribute('aria-busy', 'true');
            try {
                await capture(button);
            } catch (error) {
                alert('This browser could not draw the page as a picture (' + ((error && error.message) || error)
                    + '). Print / Save as PDF keeps the whole page.');
            } finally {
                button.disabled = false;
                button.removeAttribute('aria-busy');
            }
        }));

        // A .k-cal day's text kept on the screen (1.17.6). kit.css can only count where a day is in its calendar; a short
        // calendar at the right of a wide row opened its text past the window, cut, with a scroll bar along the page (the
        // owner, on dbabrain's restore page). Measured when the pointer or the focus reaches the day: centred over it if
        // that fits, else moved just enough to stay inside the window and every box on the way up that clips it; a text
        // wider than all of that room wraps (--k-cal-tip-max). Below 992 px kit.css shows it as a bar along the screen's foot.
        let measure = null;
        const ROOM = 8;
        const placeTip = (event) => {
            const day = event.target && event.target.closest ? event.target.closest('.k-cal__day[aria-label]') : null;
            if (!day) return;
            if (!measure) {
                measure = document.createElement('span');
                measure.className = 'k-cal__tip-measure';
                measure.setAttribute('aria-hidden', 'true');
                document.body.append(measure);
            }
            measure.textContent = day.getAttribute('aria-label');
            const width = measure.getBoundingClientRect().width;
            let left = 0;
            let right = root.clientWidth;
            for (let box = day.parentElement; box && box !== document.body && box !== root; box = box.parentElement) {
                if (getComputedStyle(box).overflowX === 'visible') continue;
                const edge = box.getBoundingClientRect();
                left = Math.max(left, edge.left);
                right = Math.min(right, edge.right);
            }
            const room = Math.max(0, right - left - 2 * ROOM);
            const cell = day.getBoundingClientRect();
            const shown = Math.min(width, room);
            const centred = cell.left + cell.width / 2 - shown / 2;
            const x = Math.min(Math.max(centred, left + ROOM), right - ROOM - shown);
            day.style.setProperty('--k-cal-tip-x', Math.round(x - cell.left) + 'px');
            day.style.setProperty('--k-cal-tip-max', Math.floor(room) + 'px');
            day.setAttribute('data-k-tip', '');
        };
        document.addEventListener('pointerover', placeTip, { passive: true });
        document.addEventListener('focusin', placeTip);
    };

    // The app frame (1.2.0): [data-k-side-fold] folds the side menu to its icons (wide screens, remembered under
    // "k-side"); [data-k-side-open] opens it as a drawer (narrow screens), closed by its backdrop, Escape or a link
    // followed. A side link whose href is the page's address or hash is marked aria-current, and its group opens.
    const app = () => {
        const side = document.querySelector('[data-k-side]');
        if (!side) return;
        const folds = [...document.querySelectorAll('[data-k-side-fold]')];
        const showFold = () => folds.forEach((button) => button.setAttribute('aria-pressed', String(root.getAttribute('data-k-side') === 'folded')));
        folds.forEach((button) => button.addEventListener('click', () => {
            const folded = root.getAttribute('data-k-side') === 'folded';
            if (folded) root.removeAttribute('data-k-side'); else root.setAttribute('data-k-side', 'folded');
            try { if (folded) localStorage.removeItem('k-side'); else localStorage.setItem('k-side', 'folded'); } catch (e) { /* not kept */ }
            showFold();
        }));
        showFold();
        let backdrop = document.querySelector('.k-side-backdrop');
        if (!backdrop) {
            backdrop = document.createElement('div');
            backdrop.className = 'k-side-backdrop';
            backdrop.hidden = true;
            side.after(backdrop);
        }
        const opens = [...document.querySelectorAll('[data-k-side-open]')];
        const setOpen = (open) => {
            side.classList.toggle('is-open', open);
            backdrop.hidden = !open;
            opens.forEach((button) => button.setAttribute('aria-expanded', String(open)));
        };
        opens.forEach((button) => button.addEventListener('click', () => setOpen(!side.classList.contains('is-open'))));
        backdrop.addEventListener('click', () => setOpen(false));
        side.querySelectorAll('a[href]').forEach((link) => link.addEventListener('click', () => setOpen(false)));
        document.addEventListener('keydown', (event) => { if (event.key === 'Escape' && side.classList.contains('is-open')) setOpen(false); });
        // 1.10.0: a section or group with data-k-keep="id" is remembered open or closed ("k-side-open", the ids open);
        // folded at first. The one holding the page shown opens by itself, every level of it.
        const KEEP = 'k-side-open';
        const kept = () => { try { return JSON.parse(localStorage.getItem(KEEP) || '[]'); } catch (e) { return []; } };
        const keeps = [...side.querySelectorAll('details[data-k-keep]')];
        const openKept = kept();
        keeps.forEach((part) => { if (openKept.includes(part.dataset.kKeep)) part.open = true; });
        const openTo = (link) => { for (let part = link.closest('details'); part; part = part.parentElement.closest('details')) part.open = true; };
        side.querySelectorAll('[aria-current]').forEach(openTo);
        keeps.forEach((part) => part.addEventListener('toggle', () => {
            const ids = new Set(kept());
            if (part.open) ids.add(part.dataset.kKeep); else ids.delete(part.dataset.kKeep);
            try { localStorage.setItem(KEEP, JSON.stringify([...ids])); } catch (e) { /* not kept */ }
        }));
        // A side link whose href is the page's address or hash is marked aria-current.
        const mark = () => {
            const here = location.hash || location.pathname;
            side.querySelectorAll('a[href]').forEach((link) => {
                const href = link.getAttribute('href');
                const current = href === here || (href.length > 1 && here.startsWith(href + '/'));
                if (current) {
                    link.setAttribute('aria-current', 'page');
                    openTo(link);
                } else link.removeAttribute('aria-current');
            });
        };
        addEventListener('hashchange', mark);
        mark();
    };

    // A newer build on the server (1.14.0, kit-bs 1.13.0's rule from petweb, the owner 2026-12-04: "các file tĩnh phải gắn version
    // như petweb, để tự lấy file mới nhất"). Every file a page names carries its content's stamp, so a page loaded afresh never
    // mixes versions; this is for the page already open - an app left open for days (ops) or a guide in a back tab.
    // scripts/build.py marks every page <html data-k-build="<hash of the whole build>" data-k-version-source="/kit/site-version.json">
    // and writes that file ({site, version, build}, never cached). Asked when the tab comes back and every 15 minutes while
    // shown; a newer build shows a notice with a reload link, reloads a hidden tab once, and reloads an app at its next
    // #page - never over an open dialog or a box being typed in.
    const fresh = () => {
        const build = root.getAttribute('data-k-build');
        const source = root.getAttribute('data-k-version-source');
        if (!build || !source || !window.fetch) return;
        const vi = (root.getAttribute('lang') || '').startsWith('vi');
        let newer = null;
        let askedAt = 0;
        const busy = () => {
            if (document.querySelector('dialog[open], [aria-modal="true"]:not([hidden])')) return true;
            const el = document.activeElement;
            return !!(el && (el.isContentEditable || (el.matches && el.matches('input, textarea, select') && el.value !== el.defaultValue)));
        };
        const reloadOnce = () => {
            try {
                if (sessionStorage.getItem('k-reloaded-for') === newer.build) return;
                sessionStorage.setItem('k-reloaded-for', newer.build);
            } catch (e) { return; }
            location.reload();
        };
        const notice = () => {
            const box = document.createElement('div');
            box.className = 'k-version-notice';
            box.setAttribute('role', 'status');
            const text = document.createElement('span');
            const version = newer.version ? ' ' + newer.version : '';
            text.textContent = vi ? 'Đã có bản mới' + version + '.' : 'A new version' + version + ' is out.';
            const link = document.createElement('a');
            link.href = location.href;
            link.textContent = vi ? 'Tải lại' : 'Reload';
            link.addEventListener('click', (event) => { event.preventDefault(); location.reload(); });
            box.append(text, link);
            document.body.append(box);
        };
        const seen = (answer) => {
            if (!answer || !answer.build || answer.build === build || newer) return;
            newer = answer;
            notice();
            if (document.visibilityState === 'hidden' && !busy()) reloadOnce();
        };
        const ask = () => {
            if (newer || Date.now() - askedAt < 60e3) return;
            askedAt = Date.now();
            fetch(source, { cache: 'no-store', credentials: 'same-origin' })
                .then((answer) => (answer.ok ? answer.json() : null))
                .then(seen)
                .catch(() => { /* offline: next time */ });
        };
        document.addEventListener('visibilitychange', () => {
            if (document.visibilityState === 'visible') ask();
            else if (newer && !busy()) reloadOnce();
        });
        addEventListener('pageshow', (event) => { if (event.persisted) ask(); });
        // An app's pages are #fragments: moving to another is the quiet moment to take the new build.
        addEventListener('hashchange', () => { if (newer && !busy()) reloadOnce(); });
        setInterval(() => { if (document.visibilityState === 'visible') ask(); }, 15 * 60e3);
        ask();
    };

    // The corner box (1.19.0, k-assist; the owner, 2026-12-11: "nên có thêm chức năng, để lại ý kiến, chat với trợ lý dbabrain ...
    // giống này (góc phải)"): a button at the bottom right opens a panel of four tabs - ask the site's assistant, leave feedback,
    // report a bug on this page, the ways to get in touch. Only on a page the build marked <html data-k-assist="<api>/"> (site.json
    // "assist"), its contact list in <script type="application/json" id="k-assist">. The site answers <api>chat {messages, lang,
    // page} -> {text} or {reason}, and <api>feedback {kind, message, email, page, lang, nonce} -> {state}. The talk is kept in this
    // tab only (sessionStorage), so it follows the visitor from page to page and is gone with the tab.
    const assist = () => {
        const api = root.getAttribute('data-k-assist');
        if (!api || document.querySelector('.k-assist')) return;
        let config = {};
        try { config = JSON.parse((document.getElementById('k-assist') || {}).textContent || '{}'); } catch (e) { config = {}; }
        const vi = (root.lang || '').toLowerCase().startsWith('vi');
        const T = vi ? {
            title: 'Trợ lý dbabrain', open: 'Mở trợ lý dbabrain', close: 'Đóng',
            tabs: ['Hỏi đáp', 'Ý kiến', 'Báo lỗi', 'Liên hệ'],
            hello: 'Xin chào! Hỏi tôi về DBA Brain, MCP, các guide hay công việc DBA. Tôi trả lời từ nội dung của dbabrain.dev.',
            ask: 'Nhập câu hỏi…', send: 'Gửi', again: 'Cuộc mới', thinking: 'Đang trả lời…',
            fine: 'AI có thể sai.',
            client: 'Hôm nay bạn đã hỏi đủ số câu. Hãy để lại câu hỏi, câu trả lời sẽ được gửi qua email.',
            rate: 'Trợ lý đang bận, thử lại sau ít phút.',
            spent: 'Trợ lý đang tạm nghỉ. Hãy để lại câu hỏi, câu trả lời sẽ được gửi qua email.',
            bad: 'Câu hỏi quá dài, hoặc cuộc trò chuyện đã dài: bấm "Cuộc mới".',
            net: 'Không kết nối được. Thử lại sau.', leave: 'Gửi câu hỏi này qua tin nhắn',
            feedback: 'Ý kiến của bạn về DBA Brain, dbabrain.dev hay công việc DBA', bug: 'Trang này có gì sai?',
            question: 'Câu hỏi của bạn', page: 'Trang', email: 'Email (nếu muốn được trả lời)',
            sent: 'Đã nhận. Cảm ơn bạn!', busy: 'Bạn đã gửi nhiều tin trong giờ qua, thử lại sau.',
            off: 'Chưa gửi được. Thử lại sau, hoặc gửi email.', contact: 'Hoặc liên hệ trực tiếp:',
        } : {
            title: 'dbabrain assistant', open: 'Open the dbabrain assistant', close: 'Close',
            tabs: ['Ask', 'Feedback', 'Report a bug', 'Contact'],
            hello: 'Hi! Ask me about DBA Brain, MCP, the guides or DBA work. I answer from what dbabrain.dev says.',
            ask: 'Type a question…', send: 'Send', again: 'New chat', thinking: 'Answering…',
            fine: 'AI can be wrong.',
            client: "You've asked today's questions. Leave yours as a message and the answer comes by email.",
            rate: 'The assistant is busy - try again in a few minutes.',
            spent: 'The assistant is resting. Leave your question as a message and the answer comes by email.',
            bad: 'The question is too long, or the chat is: press "New chat".',
            net: 'Could not connect. Try again later.', leave: 'Send this question as a message',
            feedback: 'Your feedback on DBA Brain, dbabrain.dev or DBA work', bug: "What's wrong on this page?",
            question: 'Your question', page: 'Page', email: 'Email (if you want an answer)',
            sent: 'Received. Thank you!', busy: "You've sent several messages this hour - try again later.",
            off: 'Not sent. Try again later, or send an email.', contact: 'Or get in touch directly:',
        };
        const icon = (name) => '<svg class="k-icon" aria-hidden="true"><use href="' + SPRITE + '#' + name + '"></use></svg>';
        const esc = (text) => String(text == null ? '' : text).replace(/[&<>"']/g, (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
        const keep = (key, value) => { try { sessionStorage.setItem(key, JSON.stringify(value)); } catch (e) { /* not kept */ } };
        const kept = (key, none) => { try { const v = JSON.parse(sessionStorage.getItem(key) || 'null'); return v == null ? none : v; } catch (e) { return none; } };
        const here = location.pathname + location.search;
        const box = document.createElement('div');
        box.className = 'k-assist';
        box.setAttribute('data-k-capture-skip', '');
        const form = (kind, label) => '<form class="k-assist__form" data-kind="' + kind + '" novalidate>'
            + '<label class="k-assist__label"><span data-label>' + esc(label) + '</span><textarea class="k-input" name="message" rows="5" maxlength="4000" required></textarea></label>'
            + (kind === 'bug' ? '<p class="k-assist__fine">' + esc(T.page) + ': <code>' + esc(here) + '</code></p>' : '')
            + '<label class="k-assist__label">' + esc(T.email) + '<input class="k-input" type="email" name="email" maxlength="200" autocomplete="email"></label>'
            + '<input class="k-assist__trap" type="text" name="website" tabindex="-1" autocomplete="off" aria-hidden="true">'
            + '<button class="k-btn k-btn--primary" type="submit">' + icon('paper-plane-right') + esc(T.send) + '</button>'
            + '<p class="k-assist__said" role="status"></p></form>';
        const contacts = (config.contact || []).map((c) => {
            // the build writes the page's own label as a string; a {en, vi} pair is still read, for a page written by hand
            const label = typeof c.label === 'string' ? c.label : (c.label && (c.label[vi ? 'vi' : 'en'] || c.label.en)) || '';
            return '<a class="k-linkcard" href="' + esc(c.href) + '"' + (/^https?:/.test(c.href || '') ? ' target="_blank" rel="noopener"' : '') + '>'
                + icon(c.icon || 'arrow-up-right') + '<span>' + esc(label) + '<small>' + esc(c.text) + '</small></span></a>';
        }).join('');
        box.innerHTML = '<button class="k-assist__launch" type="button" aria-expanded="false" aria-controls="k-assist-panel" aria-label="' + esc(T.open) + '">'
            + icon('chat-circle-dots') + '</button>'
            + '<section class="k-assist__panel" id="k-assist-panel" role="dialog" aria-label="' + esc(T.title) + '" hidden>'
            + '<header class="k-assist__head">' + icon('robot') + '<strong>' + esc(T.title) + '</strong>'
            + '<button class="k-icon-btn" type="button" data-close aria-label="' + esc(T.close) + '">' + icon('x') + '</button></header>'
            + '<div class="k-assist__tabs" role="tablist">' + T.tabs.map((name, i) => '<button type="button" role="tab" aria-selected="' + (i === 0) + '" data-tab="' + i + '">' + esc(name) + '</button>').join('') + '</div>'
            + '<div class="k-assist__body" role="tabpanel" data-pane="0"><div class="k-assist__log" aria-live="polite"></div>'
            + '<form class="k-assist__ask"><textarea class="k-input" name="q" rows="2" maxlength="1500" placeholder="' + esc(T.ask) + '" aria-label="' + esc(T.ask) + '"></textarea>'
            + '<button class="k-btn k-btn--primary" type="submit" aria-label="' + esc(T.send) + '">' + icon('paper-plane-right') + '</button></form>'
            // 1.19.1: whether the talk is kept is the site's to say (site.json "assist" "note"), not the kit's
            + '<p class="k-assist__fine">' + esc(T.fine + (typeof config.note === 'string' && config.note ? ' ' + config.note : '')) + ' <button class="k-assist__link" type="button" data-again>' + esc(T.again) + '</button></p></div>'
            + '<div class="k-assist__body" role="tabpanel" data-pane="1" hidden>' + form('feedback', T.feedback) + '</div>'
            + '<div class="k-assist__body" role="tabpanel" data-pane="2" hidden>' + form('bug', T.bug) + '</div>'
            + '<div class="k-assist__body" role="tabpanel" data-pane="3" hidden><p>' + esc(T.contact) + '</p><div class="k-assist__contacts">' + contacts + '</div></div>'
            + '</section>';
        document.body.append(box);
        root.classList.add('k-has-assist');
        const launch = box.querySelector('.k-assist__launch');
        const panel = box.querySelector('.k-assist__panel');
        const log = box.querySelector('.k-assist__log');
        const ask = box.querySelector('.k-assist__ask');
        const show = (open, focus = true) => {
            panel.hidden = !open;
            launch.setAttribute('aria-expanded', String(open));
            box.classList.toggle('is-open', open);
            keep('k-assist-open', open);
            if (open && focus) (panel.querySelector('[data-pane]:not([hidden]) textarea') || panel).focus();
        };
        const tab = (i) => {
            box.querySelectorAll('[data-tab]').forEach((b) => b.setAttribute('aria-selected', String(b.dataset.tab === String(i))));
            box.querySelectorAll('[data-pane]').forEach((p) => { p.hidden = p.dataset.pane !== String(i); });
            keep('k-assist-tab', i);
        };
        launch.addEventListener('click', () => show(panel.hidden));
        box.querySelector('[data-close]').addEventListener('click', () => { show(false); launch.focus(); });
        box.addEventListener('keydown', (event) => { if (event.key === 'Escape' && !panel.hidden) { show(false); launch.focus(); } });
        box.querySelectorAll('[data-tab]').forEach((b) => b.addEventListener('click', () => tab(b.dataset.tab)));

        // An answer is plain text; an address in it becomes a link, nothing else is read as markup.
        const said = (who, text, extra) => {
            const line = document.createElement('div');
            line.className = 'k-assist__msg k-assist__msg--' + who;
            String(text).split(/(https?:\/\/[^\s)<>"]+)/).forEach((part, i) => {
                if (i % 2) {
                    const a = document.createElement('a');
                    a.href = part.replace(/[.,;:]+$/, '');
                    a.textContent = a.href;
                    if (!/^https:\/\/dbabrain\.dev\//.test(a.href)) { a.target = '_blank'; a.rel = 'noopener'; }
                    line.append(a, part.slice(a.href.length));
                } else line.append(part);
            });
            if (extra) line.append(extra);
            log.append(line);
            log.scrollTop = log.scrollHeight;
            return line;
        };
        let talk = kept('k-assist-talk', []);
        const redraw = () => {
            log.textContent = '';
            said('bot', T.hello);
            talk.forEach((m) => said(m.role === 'user' ? 'me' : 'bot', m.content));
        };
        redraw();
        const leave = (question) => {
            const button = document.createElement('button');
            button.type = 'button';
            button.className = 'k-assist__link';
            button.textContent = T.leave;
            button.addEventListener('click', () => {
                const f = box.querySelector('[data-kind="feedback"]');
                f.dataset.as = 'question';
                f.querySelector('[data-label]').textContent = T.question;
                f.querySelector('textarea').value = question;
                tab(1);
                f.querySelector('textarea').focus();
            });
            return button;
        };
        box.querySelector('[data-again]').addEventListener('click', () => { talk = []; keep('k-assist-talk', talk); redraw(); ask.q.focus(); });
        ask.q.addEventListener('keydown', (event) => { if (event.key === 'Enter' && !event.shiftKey) { event.preventDefault(); ask.requestSubmit(); } });
        ask.addEventListener('submit', async (event) => {
            event.preventDefault();
            const question = ask.q.value.trim();
            if (!question || ask.dataset.busy) return;
            ask.dataset.busy = '1';
            ask.q.value = '';
            said('me', question);
            const wait = said('bot', T.thinking);
            wait.classList.add('is-waiting');
            const asked = talk.concat({ role: 'user', content: question });
            let reason = 'net';
            try {
                const response = await fetch(api + 'chat', { method: 'POST', headers: { 'content-type': 'application/json' },
                    body: JSON.stringify({ messages: asked, lang: vi ? 'vi' : 'en', page: location.pathname }) });
                const data = await response.json().catch(() => ({}));
                if (response.ok && data.text) {
                    talk = asked.concat({ role: 'assistant', content: data.text });
                    keep('k-assist-talk', talk);
                    wait.remove();
                    said('bot', data.text);
                    reason = '';
                } else reason = data.reason || 'off';
            } catch (e) { reason = 'net'; }
            if (reason) {
                wait.remove();
                // the box's own words: 'off' (switched off, no answer) reads as resting, as a spent month does
                said('bot', T[reason === 'off' ? 'spent' : reason] || T.spent, ['client', 'spent', 'off'].includes(reason) ? leave(question) : null).classList.add('is-error');
            }
            delete ask.dataset.busy;
            ask.q.focus();
        });

        box.querySelectorAll('.k-assist__form').forEach((f) => f.addEventListener('submit', async (event) => {
            event.preventDefault();
            const out = f.querySelector('.k-assist__said');
            const message = f.message.value.trim();
            if (!message || f.dataset.busy) { f.message.focus(); return; }
            f.dataset.busy = '1';
            out.textContent = '';
            const nonce = (crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2)).slice(0, 40);
            let state = 'off';
            try {
                const response = await fetch(api + 'feedback', { method: 'POST', headers: { 'content-type': 'application/json' },
                    body: JSON.stringify({ kind: f.dataset.as || f.dataset.kind, message, email: f.email.value.trim(), page: here,
                        lang: vi ? 'vi' : 'en', nonce, website: f.website.value }) });
                state = ((await response.json().catch(() => ({}))).state) || 'off';
            } catch (e) { state = 'off'; }
            out.textContent = state === 'ok' ? T.sent : state === 'busy' ? T.busy : T.off;
            out.classList.toggle('is-ok', state === 'ok');
            if (state === 'ok') {
                f.reset();
                delete f.dataset.as;
                f.querySelector('[data-label]').textContent = f.dataset.kind === 'bug' ? T.bug : T.feedback;
            }
            delete f.dataset.busy;
        }));
        tab(kept('k-assist-tab', 0));
        if (kept('k-assist-open', false)) show(true, false);  // open again on the next page, without taking the focus
    };

    if (document.readyState === 'loading') { document.addEventListener('DOMContentLoaded', init); document.addEventListener('DOMContentLoaded', app); document.addEventListener('DOMContentLoaded', fresh); document.addEventListener('DOMContentLoaded', assist); }
    else { init(); app(); fresh(); assist(); }
})();
