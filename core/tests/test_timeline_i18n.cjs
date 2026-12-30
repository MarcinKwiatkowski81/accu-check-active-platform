const test = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const templates = path.join(__dirname, '../../templates');
const translations = fs.readFileSync(path.join(templates, '_timeline_i18n.html'), 'utf8');
const timeline = fs.readFileSync(path.join(templates, '_timeline_chart.html'), 'utf8');

function scripts(html) {
    return [...html.matchAll(/<script(?:\s[^>]*)?>([\s\S]*?)<\/script>/g)]
        .map(match => match[1]).filter(script => script.trim());
}

function makePage(filename, storage = new Map()) {
    const html = fs.readFileSync(path.join(templates, filename), 'utf8');
    assert.ok(html.includes('{% include "_timeline_i18n.html" %}'));
    assert.ok(html.includes('{% include "_timeline_chart.html" %}'));
    const translated = [...html.matchAll(/data-timeline-i18n="([^"]+)"/g)]
        .map(match => ({ dataset: { timelineI18n: match[1] } }));
    const dashboardText = [...html.matchAll(/data-i18n="([^"]+)"/g)]
        .map(match => ({ getAttribute: () => match[1] }));
    const reportText = [...html.matchAll(/data-report-i18n="([^"]+)"/g)]
        .map(match => ({ dataset: { reportI18n: match[1] } }));
    const resolution = { setAttribute(name, value) { this[name] = value; } };
    const language = {};
    const elements = new Map();
    const charts = new Map();
    const document = {
        documentElement: {},
        addEventListener() {},
        querySelectorAll(selector) {
            if (selector === '[data-timeline-i18n]') return translated;
            if (selector === '[data-timeline-resolution]') return [resolution];
            if (selector === '[data-timeline-language]') return [language];
            if (selector === '[data-i18n]') return dashboardText;
            if (selector === '[data-report-i18n]') return reportText;
            throw new Error(`Unexpected selector: ${selector}`);
        },
        getElementById(id) {
            if (!elements.has(id)) elements.set(id, {
                style: {}, getContext: () => id,
                options: Array.from({ length: 6 }, () => ({}))
            });
            return elements.get(id);
        }
    };
    class Chart {
        constructor(canvas, config) {
            assert.ok(!charts.has(canvas), `Chart already exists on ${canvas}`);
            this.canvas = canvas;
            this.config = config;
            charts.set(canvas, this);
        }
        destroy() { charts.delete(this.canvas); }
    }
    const context = vm.createContext({
        document, Chart, console, URLSearchParams,
        fetch: async () => ({ json: async () => ({ connected: false, status: 'NOT_CONNECTED' }) }),
        localStorage: {
            getItem: key => storage.get(key) ?? null,
            setItem: (key, value) => storage.set(key, value)
        }
    });
    for (const script of [...scripts(translations), ...scripts(timeline), ...scripts(html)]) {
        vm.runInContext(script, context);
    }
    const run = script => vm.runInContext(script, context);
    const text = key => translated.find(element => element.dataset.timelineI18n === key).textContent;
    const dashboardLabel = key => dashboardText.find(element => element.getAttribute() === key).innerHTML;
    const reportLabel = key => reportText.find(element => element.dataset.reportI18n === key).textContent;
    return { run, text, dashboardLabel, reportLabel, resolution, language, charts, storage, document, elements };
}

const records = [
    { index: 1, timestamp: '2024-01-01T09:00:00', mg_dL: 100, mmol_L: 5.55 },
    { index: 2, timestamp: '2024-01-02T09:00:00', mg_dL: 140, mmol_L: 7.77 }
];

test('timeline language selector is in the top bar on both pages', () => {
    const dashboard = fs.readFileSync(path.join(templates, 'index.html'), 'utf8');
    const report = fs.readFileSync(path.join(templates, 'report.html'), 'utf8');
    assert.match(dashboard.match(/<header>[\s\S]*?<\/header>/)[0], /id="timelineLanguageSelect"/);
    assert.match(report.match(/<div class="action-bar">[\s\S]*?<\/div>/)[0], /id="reportTimelineLanguage"/);
});

test('all displayed translation keys exist in English and Polish', () => {
    for (const [file, attribute, dictionary] of [
        ['index.html', 'data-i18n', 'i18n'],
        ['report.html', 'data-report-i18n', 'reportTranslations']
    ]) {
        const html = fs.readFileSync(path.join(templates, file), 'utf8');
        const keys = [...html.matchAll(new RegExp(`${attribute}="([^"]+)"`, 'g'))].map(match => match[1]);
        const page = makePage(file);
        for (const lang of ['en', 'pl']) {
            for (const key of keys) {
                assert.equal(page.run(`typeof ${dictionary}[${JSON.stringify(lang)}][${JSON.stringify(key)}]`), 'string', `${file}: ${lang}.${key}`);
            }
        }
    }
});

test('both pages aggregate readings consistently at each timeline resolution', () => {
    const readings = [
        { timestamp: '2024-01-01T12:00:00', mg_dL: 90 },
        { timestamp: '2024-01-01T12:30:00', mg_dL: 110 },
        { timestamp: '2024-01-04T12:00:00', mg_dL: 150 },
        { timestamp: '2024-02-01T12:00:00', mg_dL: 180 }
    ];
    const expected = {
        hourly: [100, 150, 180],
        daily: [100, 150, 180],
        '3day': [100, 150, 180],
        weekly: [350 / 3, 180],
        monthly: [350 / 3, 180]
    };
    for (const file of ['index.html', 'report.html']) {
        const page = makePage(file);
        for (const [resolution, values] of Object.entries(expected)) {
            const actual = page.run(
                `aggregateTimeline(${JSON.stringify(readings)}, ${JSON.stringify(resolution)}).map(p => p.value)`
            );
            assert.deepEqual(Array.from(actual), values, `${file}: ${resolution}`);
        }
    }
});

test('timeline regression handles sparse, single and coincident points', () => {
    const page = makePage('index.html');
    assert.deepEqual(
        Array.from(page.run('timelineTrendData([100, 110, 120], [0, 86400000, 172800000])')),
        [100, null, 120]
    );
    assert.deepEqual(Array.from(page.run('timelineTrendData([100], [0])')), [null]);
    assert.deepEqual(Array.from(page.run('timelineTrendData([100, 120], [0, 0])')), [null, null]);
});

test('dashboard timeline language and resolution can be changed independently', () => {
    const page = makePage('index.html');
    page.run(`rawRecords = ${JSON.stringify(records)}; dashboardAnalytics = {}; updateTimelineLanguage(); renderTimeline(rawRecords)`);
    assert.equal(page.text('resolution'), 'Resolution:');
    assert.equal(page.text('weekly'), 'Weekly');
    page.run("changeTimelineLanguage('pl')");
    assert.equal(page.text('resolution'), 'Rozdzielczość:');
    assert.equal(page.text('hourly'), 'Godzinowa');
    assert.equal(page.text('daily'), '1 dzień');
    assert.equal(page.text('3day'), '3 dni');
    assert.equal(page.text('weekly'), 'Tygodniowa');
    assert.equal(page.text('monthly'), 'Miesięczna');
    assert.equal(page.resolution['aria-label'], 'Rozdzielczość danych wykresu');
    assert.equal(page.language.value, 'pl');
    assert.equal(page.document.documentElement.lang, 'pl');
    assert.equal(page.dashboardLabel('chart_timeline_title'), 'Trend glikemii w czasie');
    assert.equal(page.dashboardLabel('btn_clinical_report'), 'Raport kliniczny');
    assert.match(page.elements.get('logbookTableBody').innerHTML, /W zakresie docelowym/);
    assert.match(page.elements.get('tirBreakdownList').innerHTML, /W zakresie docelowym/);
    assert.equal(page.charts.get('timelineChart').config.data.datasets[0].label, '1 dzień - Wygładzone odczyty');
    page.run("changeTimelineResolution('weekly')");
    assert.equal(page.charts.get('timelineChart').config.data.datasets[0].label, 'Tygodniowa - Wygładzone odczyty');
    assert.equal(page.storage.get('accu_timeline_resolution'), 'weekly');
    page.run("changeTimelineLanguage('en')");
    assert.equal(page.text('weekly'), 'Weekly');
    assert.equal(page.dashboardLabel('btn_clinical_report'), 'Clinical Report');
    assert.equal(page.charts.get('timelineChart').config.data.datasets[0].label, 'Weekly - Smoothed readouts');
});

test('report restores timeline language and can update both controls repeatedly', () => {
    const storage = new Map([['accu_timeline_language', 'pl']]);
    const page = makePage('report.html', storage);
    page.run(`updateTimelineLanguage(); updateReportLanguage(); renderReport({records: ${JSON.stringify(records)}, analytics: {}}, 70, 180)`);
    assert.equal(page.language.value, 'pl');
    assert.equal(page.text('monthly'), 'Miesięczna');
    assert.equal(page.reportLabel('title'), 'Kliniczny raport monitorowania ACCU-CHEK Active');
    assert.match(page.elements.get('repTableBody').innerHTML, /W zakresie docelowym/);
    page.run("changeReportTimelineResolution('monthly')");
    assert.equal(page.charts.get('repTimelineChart').config.data.datasets[0].label, 'Miesięczna - Wygładzone odczyty');
    page.run("changeTimelineLanguage('en')");
    assert.equal(page.text('resolution'), 'Resolution:');
    assert.equal(page.reportLabel('title'), 'ACCU-CHEK Active Clinical Monitoring Report');
    assert.equal(page.charts.get('repTimelineChart').config.data.datasets[0].label, 'Monthly - Smoothed readouts');
    assert.equal(storage.get('accu_timeline_language'), 'en');
    assert.ok(page.charts.has('repDonutChart'));
});
