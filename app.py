import base64
import json
import os
from dotenv import load_dotenv
from flask import Flask, jsonify, render_template_string, request
from google import genai

load_dotenv()

app = Flask(__name__)

ALLOWED_MIMES = {"image/jpeg", "image/png", "image/webp"}
MAX_TEXT_LENGTH = 15000
MAX_IMAGE_BYTES = 8 * 1024 * 1024

ITEM_SCHEMA = {
    "type": "object",
    "properties": {
        "id": {"type": "string"},
        "medicine": {"type": "string"},
        "dose": {"type": "string"},
        "foodInstruction": {"type": "string"},
        "purpose": {"type": "string"},
        "notes": {"type": "string"},
    },
    "required": ["id", "medicine", "dose", "foodInstruction", "purpose", "notes"],
}

CARE_PLAN_SCHEMA = {
    "type": "object",
    "properties": {
        "title": {"type": "string"},
        "summary": {"type": "string"},
        "schedule": {
            "type": "object",
            "properties": {
                "morning": {"type": "array", "items": ITEM_SCHEMA},
                "afternoon": {"type": "array", "items": ITEM_SCHEMA},
                "evening": {"type": "array", "items": ITEM_SCHEMA},
                "night": {"type": "array", "items": ITEM_SCHEMA},
            },
            "required": ["morning", "afternoon", "evening", "night"],
        },
        "warnings": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "title": {"type": "string"},
                    "detail": {"type": "string"},
                    "urgency": {"type": "string", "enum": ["watch", "urgent"]},
                },
                "required": ["title", "detail", "urgency"],
            },
        },
        "doctorQuestions": {"type": "array", "items": {"type": "string"}},
        "unclearItems": {"type": "array", "items": {"type": "string"}},
        "disclaimer": {"type": "string"},
    },
    "required": [
        "title",
        "summary",
        "schedule",
        "warnings",
        "doctorQuestions",
        "unclearItems",
        "disclaimer",
    ],
}


def get_system_instruction(language: str) -> str:
    if language == "hi":
        lang_rule = (
            "Write every explanation, title, summary, food instruction, purpose, "
            "note, warning, doctor question, unclear item, and disclaimer in clear, "
            "everyday Hindi (Devanagari). Keep exact medicine names readable "
            '(e.g., "Metformin (मेटफॉर्मिन)").'
        )
    else:
        lang_rule = (
            "Write everything in warm, calm, plain English suitable for an older "
            "adult or family caregiver with no medical background."
        )

    return "\n".join(
        [
            "You are CarePlain, a calm healthcare education assistant that simplifies prescriptions, discharge notes, and lab summaries.",
            lang_rule,
            "- NEVER invent, change, or guess a dose, frequency, or duration not supported by the source.",
            "- Expand abbreviations accurately: OD=once daily, BD=twice daily, TDS=three times daily, HS=bedtime, AC=before food, PC=after food, SOS/PRN=as needed.",
            "- List any ambiguous or illegible details in unclearItems.",
            "- Return strictly valid JSON matching the requested schema.",
        ]
    )


HTML_PAGE = r"""<!doctype html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>CarePlain — Plain-Language Care Schedules</title>
  <style>
    :root {
      --canvas: #f5f7f6;
      --surface: #ffffff;
      --muted-bg: #edf2f0;
      --border: #d5dfdc;
      --ink: #122422;
      --ink-muted: #425855;
      --accent: #0f6a5f;
      --accent-hover: #0a524a;
      --accent-soft: #e6f2ef;
      --warn-bg: #fdf6e9;
      --warn-border: #e2c286;
      --warn-ink: #6a4408;
      --danger-bg: #fcf1f1;
      --danger-border: #dfb4b4;
      --danger-ink: #7a2121;
      font-size: 16px;
    }
    html[data-size="large"] { font-size: 18px; }
    html[data-size="xlarge"] { font-size: 20px; }
    html[data-contrast="high"] {
      --canvas: #fff;
      --surface: #fff;
      --border: #111;
      --ink: #000;
      --ink-muted: #1a1a1a;
      --accent: #00473d;
      --accent-soft: #dff0ec;
      --warn-bg: #fff9db;
      --warn-border: #000;
      --danger-bg: #ffe9e9;
      --danger-border: #000;
    }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      font-family: system-ui, -apple-system, "Segoe UI", "Noto Sans Devanagari", sans-serif;
      background: var(--canvas);
      color: var(--ink);
      line-height: 1.5;
    }
    header {
      position: sticky; top: 0; z-index: 20;
      background: var(--surface);
      border-bottom: 1px solid var(--border);
    }
    .bar, .a11y, main, footer {
      max-width: 1180px;
      margin: 0 auto;
      padding: 0 1.25rem;
    }
    .bar {
      height: 60px;
      display: flex; align-items: center; justify-content: space-between; gap: 1rem;
    }
    .brand { font-weight: 700; font-size: 1.25rem; color: var(--ink); text-decoration: none; }
    .a11y-wrap { background: var(--muted-bg); border-top: 1px solid var(--border); }
    .a11y {
      padding-top: .55rem; padding-bottom: .55rem;
      display: flex; flex-wrap: wrap; align-items: center; justify-content: space-between; gap: .75rem;
    }
    .row { display: flex; flex-wrap: wrap; align-items: center; gap: .5rem; }
    button, select, textarea, input[type="file"] { font: inherit; }
    .btn {
      border: 1px solid var(--border);
      background: var(--surface);
      color: var(--ink);
      padding: .45rem .8rem;
      border-radius: .45rem;
      font-size: .8rem;
      font-weight: 600;
      cursor: pointer;
    }
    .btn:focus-visible, textarea:focus-visible, input:focus-visible {
      outline: 3px solid var(--accent);
      outline-offset: 2px;
    }
    .btn.primary { background: var(--accent); border-color: var(--accent); color: #fff; }
    .btn.primary:hover:not(:disabled) { background: var(--accent-hover); }
    .btn.active { background: var(--accent); border-color: var(--accent); color: #fff; }
    .btn:disabled { opacity: .55; cursor: not-allowed; }
    main { padding-top: 2rem; padding-bottom: 3rem; }
    h1 { font-size: clamp(1.9rem, 3.4vw, 2.75rem); line-height: 1.12; margin: .4rem 0 .7rem; }
    .lead { color: var(--ink-muted); max-width: 68ch; margin: 0 0 1.75rem; }
    .grid { display: grid; grid-template-columns: 1fr; gap: 1.5rem; align-items: start; }
    @media (min-width: 960px) { .grid { grid-template-columns: 5fr 7fr; } }
    .card {
      background: var(--surface);
      border: 1px solid var(--border);
      border-radius: .75rem;
      padding: 1.25rem;
    }
    textarea {
      width: 100%; min-height: 165px;
      padding: .75rem;
      border: 1px solid var(--border);
      border-radius: .5rem;
      background: var(--canvas);
      color: var(--ink);
      resize: vertical;
    }
    .sample-btn {
      width: 100%; text-align: left; margin-top: .5rem;
      padding: .7rem .85rem;
      border: 1px solid var(--border);
      border-radius: .5rem;
      background: var(--canvas);
      color: var(--ink);
      cursor: pointer;
    }
    .sample-btn:hover { background: var(--accent-soft); border-color: var(--accent); }
    .slot { margin-top: 1.25rem; }
    .slot h4 { margin: 0 0 .5rem; padding-bottom: .3rem; border-bottom: 1px solid var(--border); }
    .dose {
      display: flex; gap: .75rem; align-items: flex-start;
      padding: .85rem; margin-top: .5rem;
      border: 1px solid var(--border); border-radius: .5rem;
      background: var(--canvas);
    }
    .dose.done { background: var(--accent-soft); border-color: var(--accent); }
    .dose.done strong { text-decoration: line-through; color: var(--ink-muted); }
    .dose input[type="checkbox"] { width: 1.2rem; height: 1.2rem; margin-top: .15rem; accent-color: var(--accent); }
    .alert {
      padding: .8rem .95rem; border-radius: .5rem; margin-top: .75rem;
      border: 1px solid var(--warn-border); background: var(--warn-bg); color: var(--warn-ink);
    }
    .alert.urgent { border-color: var(--danger-border); background: var(--danger-bg); color: var(--danger-ink); }
    .error {
      padding: .75rem; border-radius: .5rem; margin-top: .75rem;
      border: 1px solid var(--danger-border); background: var(--danger-bg); color: var(--danger-ink);
      font-size: .9rem;
    }
    .meta { color: var(--ink-muted); font-size: .82rem; }
    .saved-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(260px, 1fr)); gap: 1rem; margin-top: 1rem; }
    .disclaimer {
      margin-top: 1.5rem; padding: .9rem;
      background: var(--muted-bg); border-radius: .5rem;
      font-size: .82rem; color: var(--ink-muted);
    }
    @media print {
      .no-print { display: none !important; }
      body { background: #fff; color: #000; }
      .grid { display: block; }
      .card { border: none; padding: 0; }
    }
  </style>
</head>
<body>
  <header class="no-print">
    <div class="bar">
      <a class="brand" href="#top">CarePlain</a>
      <button class="btn primary" onclick="resetInput()">New note</button>
    </div>
    <div class="a11y-wrap">
      <div class="a11y">
        <div class="row">
          <span class="meta">Text size</span>
          <button class="btn active" data-size-btn="normal" onclick="setSize('normal')">A</button>
          <button class="btn" data-size-btn="large" onclick="setSize('large')">A+</button>
          <button class="btn" data-size-btn="xlarge" onclick="setSize('xlarge')">A++</button>
          <button class="btn" id="contrastBtn" onclick="toggleContrast()">High contrast: Off</button>
        </div>
        <div class="row">
          <button class="btn" id="speakBtn" onclick="toggleSpeech()" disabled>Read aloud</button>
          <button class="btn" id="stopBtn" onclick="stopSpeech()" style="display:none">Stop</button>
        </div>
      </div>
    </div>
  </header>

  <main id="top">
    <div class="no-print">
      <p class="meta" style="color:var(--accent);font-weight:600">Health, Education &amp; Accessibility</p>
      <h1>Turn confusing medical notes into a calm daily plan.</h1>
      <p class="lead">Paste a prescription, upload a photo, or try a realistic sample to get a Morning-to-Night schedule, warning cues, and 3 doctor questions in English or simple Hindi.</p>
    </div>

    <div class="grid">
      <section class="card no-print">
        <div class="row" style="justify-content:space-between;margin-bottom:.75rem">
          <strong>Add prescription or note</strong>
          <div class="row">
            <button class="btn active" id="langEn" onclick="setLang('en')">English</button>
            <button class="btn" id="langHi" onclick="setLang('hi')">हिन्दी</button>
          </div>
        </div>

        <label for="noteInput" class="meta">Prescription, discharge summary, or lab note</label>
        <textarea id="noteInput" placeholder="Paste text such as: Tab. Metformin 500mg BD PC..."></textarea>

        <div style="margin-top:.75rem">
          <label for="imgInput" class="meta">Or upload a prescription photo (PNG, JPG, WebP)</label><br />
          <input id="imgInput" type="file" accept="image/png,image/jpeg,image/webp" onchange="handleImage(event)" style="margin-top:.35rem;font-size:.82rem" />
          <div id="imgStatus" class="meta" style="margin-top:.25rem"></div>
        </div>

        <div id="errorBox" class="error" style="display:none" role="alert"></div>

        <button class="btn primary" id="simplifyBtn" onclick="simplify()" style="width:100%;margin-top:1rem;padding:.7rem">
          Simplify care plan
        </button>

        <div style="margin-top:1.25rem;padding-top:1rem;border-top:1px solid var(--border)">
          <span class="meta" style="font-weight:600">Try a realistic sample (one click)</span>
          <button class="sample-btn" onclick="runSample(0)"><strong>Diabetes &amp; blood pressure Rx</strong><br /><span class="meta">Adult follow-up · 4 medicines</span></button>
          <button class="sample-btn" onclick="runSample(1)"><strong>Child fever &amp; ear infection note</strong><br /><span class="meta">Pediatric OPD · Syrup + ORS</span></button>
          <button class="sample-btn" onclick="runSample(2)"><strong>Post-surgery discharge &amp; lab summary</strong><br /><span class="meta">Hospital discharge · Wound care + antibiotics</span></button>
        </div>
      </section>

      <section class="card" id="resultCard" aria-live="polite">
        <p class="meta" style="color:var(--accent);font-weight:600">Your care schedule</p>
        <h2 style="margin:.3rem 0">Clear daily guidance will appear here.</h2>
        <p class="lead" style="margin:0">Paste a note, upload a photo, or click a sample on the left.</p>
      </section>
    </div>

    <section class="no-print" style="margin-top:2.5rem;padding-top:1.5rem;border-top:1px solid var(--border)">
      <h2 style="margin:0">Saved care plans</h2>
      <div id="savedList" class="saved-grid"></div>
    </section>
  </main>

  <footer class="no-print meta" style="padding-bottom:2rem">
    CarePlain is an educational care-schedule aid, not medical advice. Always confirm dosing with your doctor or pharmacist.
  </footer>

  <script>
    const SAMPLES = [
      `Rx — Dr. A. Deshmukh, Internal Medicine\nPatient: Age 64 | Follow-up: 4 weeks\nDx: T2DM (HbA1c 7.9%), Essential HTN (BP 144/88)\n1. Tab. Metformin 500mg ER — 1 tab BD PC x 30 days\n2. Tab. Telmisartan 40mg — 1 tab OD morning AC\n3. Tab. Glimepiride 1mg — 1 tab OD before breakfast\n4. Cap. Cholecalciferol (Vit D3) 60,000 IU — 1 cap weekly Sunday evening x 8 weeks\nLabs: FBS, HbA1c, KFT before next visit.`,
      `Pediatric OPD Summary — Child Age 6 (20 kg)\nDx: Acute otitis media with viral fever\n1. Syp. Amoxicillin 250mg/5mL — 5 mL TDS PC x 5 days\n2. Syp. Paracetamol 250mg/5mL — 5 mL SOS for temp > 100.4°F (min gap 6 hrs, max 4 doses/24 hrs)\n3. Nasal saline drops — 2 drops each nostril BD\n4. ORS — 100 mL small sips after fever spikes.\nRed flags: Fever > 72 hrs, severe ear swelling, stiff neck, drowsiness.`,
      `Discharge Summary — Day 2 post laparoscopic appendectomy\nLabs: WBC 11.4 (down from 15.2), Hb 12.8 g/dL\n1. Tab. Cefuroxime 500mg — 1 tab BD PC x 5 days\n2. Tab. Pantoprazole 40mg — 1 tab OD morning AC x 7 days\n3. Tab. Paracetamol 650mg — 1 tab TID PC x 3 days, then SOS\n4. Cap. Lactobacillus probiotic — 1 cap HS x 5 days\nKeep dressing dry 48 hrs. Avoid lifting > 5 kg for 2 weeks.`
    ];

    const SLOTS = [
      { id: 'morning', en: 'Morning', hi: 'सुबह' },
      { id: 'afternoon', en: 'Afternoon', hi: 'दोपहर' },
      { id: 'evening', en: 'Evening', hi: 'शाम' },
      { id: 'night', en: 'Night', hi: 'रात' },
    ];

    let lang = 'en';
    let imageBase64 = null;
    let imageMimeType = null;
    let plans = JSON.parse(localStorage.getItem('careplain_py_plans') || '[]');
    let activeId = plans[0]?.id || null;
    let speechState = 'idle';

    function setSize(size) {
      document.documentElement.dataset.size = size;
      document.querySelectorAll('[data-size-btn]').forEach(b =>
        b.classList.toggle('active', b.dataset.sizeBtn === size)
      );
    }

    function toggleContrast() {
      const high = document.documentElement.dataset.contrast === 'high';
      document.documentElement.dataset.contrast = high ? 'standard' : 'high';
      document.getElementById('contrastBtn').textContent = `High contrast: ${high ? 'Off' : 'On'}`;
    }

    function setLang(l) {
      lang = l;
      document.getElementById('langEn').classList.toggle('active', l === 'en');
      document.getElementById('langHi').classList.toggle('active', l === 'hi');
    }

    function handleImage(e) {
      const file = e.target.files[0];
      if (!file) return;
      const reader = new FileReader();
      reader.onload = () => {
        const res = String(reader.result);
        imageBase64 = res.split(',')[1];
        imageMimeType = file.type;
        document.getElementById('imgStatus').textContent = `Attached: ${file.name}`;
      };
      reader.readAsDataURL(file);
    }

    function resetInput() {
      document.getElementById('noteInput').value = '';
      document.getElementById('imgInput').value = '';
      document.getElementById('imgStatus').textContent = '';
      imageBase64 = null;
      imageMimeType = null;
      hideError();
      stopSpeech();
    }

    function showError(msg) {
      const box = document.getElementById('errorBox');
      box.textContent = msg;
      box.style.display = 'block';
    }

    function hideError() {
      document.getElementById('errorBox').style.display = 'none';
    }

    async function runSample(idx) {
      imageBase64 = null;
      imageMimeType = null;
      document.getElementById('imgStatus').textContent = '';
      document.getElementById('noteInput').value = SAMPLES[idx];
      await simplify();
    }

    async function simplify() {
      hideError();
      stopSpeech();
      const text = document.getElementById('noteInput').value.trim();
      if (!text && !imageBase64) {
        showError('Please paste medical text or upload a prescription image.');
        return;
      }
      const btn = document.getElementById('simplifyBtn');
      btn.disabled = true;
      btn.textContent = 'Simplifying note...';
      try {
        const res = await fetch('/api/simplify', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ text, imageBase64, imageMimeType, language: lang }),
        });
        const data = await res.json();
        if (!res.ok || !data.plan) {
          showError(data.error || 'Unable to simplify this note.');
          return;
        }
        const entry = {
          id: 'cp-' + Date.now(),
          createdAt: new Date().toLocaleDateString(),
          language: data.language,
          plan: data.plan,
          takenIds: [],
        };
        plans.unshift(entry);
        activeId = entry.id;
        saveAndRender();
      } catch {
        showError('Network error while reaching the server.');
      } finally {
        btn.disabled = false;
        btn.textContent = 'Simplify care plan';
      }
    }

    function getActive() {
      return plans.find(p => p.id === activeId) || null;
    }

    function toggleTaken(itemId) {
      const entry = getActive();
      if (!entry) return;
      const idx = entry.takenIds.indexOf(itemId);
      if (idx >= 0) entry.takenIds.splice(idx, 1);
      else entry.takenIds.push(itemId);
      saveAndRender();
    }

    function saveAndRender() {
      localStorage.setItem('careplain_py_plans', JSON.stringify(plans));
      renderActive();
      renderSaved();
    }

    function escapeHtml(s) {
      return String(s || '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
    }

    function renderActive() {
      const card = document.getElementById('resultCard');
      const entry = getActive();
      document.getElementById('speakBtn').disabled = !entry;
      if (!entry) return;

      const { plan, language, takenIds } = entry;
      const takenSet = new Set(takenIds);

      let html = `
        <p class="meta" style="color:var(--accent);font-weight:600">${language === 'hi' ? 'सरल हिन्दी' : 'Plain English'} · ${escapeHtml(entry.createdAt)}</p>
        <h2 style="margin:.25rem 0 .5rem">${escapeHtml(plan.title)}</h2>
        <p style="margin:0 0 1rem;color:var(--ink-muted)">${escapeHtml(plan.summary)}</p>
        <div class="row no-print" style="margin-bottom:1rem">
          <button class="btn primary" onclick="copySchedule()">Copy schedule</button>
          <button class="btn" onclick="window.print()">Print</button>
        </div>
      `;

      if (plan.unclearItems?.length) {
        html += `<div class="alert"><strong>Please double-check:</strong><ul>${plan.unclearItems.map(i => `<li>${escapeHtml(i)}</li>`).join('')}</ul></div>`;
      }

      for (const s of SLOTS) {
        const items = plan.schedule?.[s.id] || [];
        if (!items.length) continue;
        html += `<div class="slot"><h4>${language === 'hi' ? s.hi : s.en}</h4>`;
        for (const item of items) {
          const done = takenSet.has(item.id);
          html += `
            <label class="dose ${done ? 'done' : ''}">
              <input type="checkbox" ${done ? 'checked' : ''} onchange="toggleTaken('${escapeHtml(item.id)}')" />
              <div>
                <strong>${escapeHtml(item.medicine)}</strong> — <span class="meta">${escapeHtml(item.dose)}</span><br />
                <span>${escapeHtml(item.foodInstruction)}</span><br />
                <span class="meta">${escapeHtml(item.purpose)} ${item.notes ? '· ' + escapeHtml(item.notes) : ''}</span>
              </div>
            </label>`;
        }
        html += `</div>`;
      }

      if (plan.warnings?.length) {
        html += `<h3 style="margin-top:1.5rem">${language === 'hi' ? 'ध्यान देने योग्य लक्षण' : 'Key things to watch for'}</h3>`;
        for (const w of plan.warnings) {
          html += `<div class="alert ${w.urgency === 'urgent' ? 'urgent' : ''}">
            <span class="meta" style="color:inherit;font-weight:700">${w.urgency === 'urgent' ? 'Contact doctor promptly' : 'Watch closely'}</span><br />
            <strong>${escapeHtml(w.title)}:</strong> ${escapeHtml(w.detail)}
          </div>`;
        }
      }

      if (plan.doctorQuestions?.length) {
        html += `<h3 style="margin-top:1.5rem">${language === 'hi' ? 'डॉक्टर से पूछने के 3 सवाल' : '3 questions for your next doctor visit'}</h3><ol>`;
        html += plan.doctorQuestions.map(q => `<li>${escapeHtml(q)}</li>`).join('') + `</ol>`;
      }

      html += `<div class="disclaimer"><strong>Medical disclaimer:</strong> ${escapeHtml(plan.disclaimer)}</div>`;
      card.innerHTML = html;
    }

    function renderSaved() {
      const box = document.getElementById('savedList');
      if (!plans.length) {
        box.innerHTML = '<p class="meta">No saved plans yet.</p>';
        return;
      }
      box.innerHTML = plans.map(p => `
        <div class="card">
          <div class="meta">${p.language === 'hi' ? 'Simple Hindi' : 'English'} · ${escapeHtml(p.createdAt)}</div>
          <strong style="display:block;margin:.3rem 0">${escapeHtml(p.plan.title)}</strong>
          <div class="row" style="margin-top:.75rem">
            <button class="btn" onclick="openPlan('${p.id}')">Open</button>
            <button class="btn" onclick="deletePlan('${p.id}')">Delete</button>
          </div>
        </div>
      `).join('');
    }

    function openPlan(id) { stopSpeech(); activeId = id; renderActive(); window.scrollTo({ top: 0, behavior: 'smooth' }); }
    function deletePlan(id) {
      plans = plans.filter(p => p.id !== id);
      if (activeId === id) activeId = plans[0]?.id || null;
      saveAndRender();
    }

    async function copySchedule() {
      const entry = getActive();
      if (!entry) return;
      const lines = [entry.plan.title, entry.plan.summary, ''];
      for (const s of SLOTS) {
        const items = entry.plan.schedule[s.id] || [];
        if (!items.length) continue;
        lines.push(entry.language === 'hi' ? s.hi : s.en);
        for (const i of items) {
          lines.push(`- ${i.medicine} (${i.dose}) — ${i.foodInstruction}`);
        }
      }
      lines.push('', entry.plan.disclaimer);
      await navigator.clipboard.writeText(lines.join('\n'));
      alert('Schedule copied for sharing!');
    }

    function toggleSpeech() {
      const entry = getActive();
      if (!entry || !('speechSynthesis' in window)) return;
      const synth = window.speechSynthesis;
      if (speechState === 'speaking') {
        synth.pause(); speechState = 'paused';
        document.getElementById('speakBtn').textContent = 'Resume audio';
        return;
      }
      if (speechState === 'paused') {
        synth.resume(); speechState = 'speaking';
        document.getElementById('speakBtn').textContent = 'Pause audio';
        return;
      }
      synth.cancel();
      const text = [entry.plan.title, entry.plan.summary, ...entry.plan.doctorQuestions].join('. ');
      const u = new SpeechSynthesisUtterance(text);
      u.lang = entry.language === 'hi' ? 'hi-IN' : 'en-IN';
      u.onend = stopSpeech;
      synth.speak(u);
      speechState = 'speaking';
      document.getElementById('speakBtn').textContent = 'Pause audio';
      document.getElementById('stopBtn').style.display = 'inline-block';
    }

    function stopSpeech() {
      if ('speechSynthesis' in window) window.speechSynthesis.cancel();
      speechState = 'idle';
      document.getElementById('speakBtn').textContent = 'Read aloud';
      document.getElementById('stopBtn').style.display = 'none';
    }

    renderActive();
    renderSaved();
  </script>
</body>
</html>
"""


@app.route("/")
def index():
    return render_template_string(HTML_PAGE)


@app.route("/api/simplify", methods=["POST"])
def simplify():
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return jsonify({"error": "GEMINI_API_KEY is not set in your environment."}), 503

    data = request.get_json(silent=True) or {}
    language = "hi" if data.get("language") == "hi" else "en"
    raw_text = str(data.get("text") or "").strip()
    img_b64 = str(data.get("imageBase64") or "").strip()
    img_mime = str(data.get("imageMimeType") or "").strip()

    if not raw_text and not img_b64:
        return jsonify({"error": "Please paste medical notes or upload an image."}), 400
    if len(raw_text) > MAX_TEXT_LENGTH:
        return jsonify({"error": "Please shorten the text to under 15,000 characters."}), 400

    if img_b64:
        if img_mime not in ALLOWED_MIMES:
            return jsonify({"error": "Please upload a PNG, JPG, or WebP image."}), 400
        try:
            raw_bytes = base64.b64decode(img_b64)
        except Exception:
            return jsonify({"error": "Invalid image data."}), 400
        if len(raw_bytes) > MAX_IMAGE_BYTES:
            return jsonify({"error": "Image must be smaller than 8 MB."}), 400

    client = genai.Client(api_key=api_key)

    prompt = (
        f"Simplify the following medical note into a structured daily care plan:\n\n{raw_text}"
        if raw_text
        else "Read the attached prescription image carefully and simplify it into a structured daily care plan."
    )

    if img_b64:
        input_payload = [
            {"type": "image", "mime_type": img_mime, "data": img_b64},
            {"type": "text", "text": prompt},
        ]
    else:
        input_payload = prompt

    try:
        interaction = client.interactions.create(
            model="gemini-helium",
            input=input_payload,
            system_instruction=get_system_instruction(language),
            generation_config={"thinking_level": "low"},
            response_format={
                "type": "text",
                "mime_type": "application/json",
                "schema": CARE_PLAN_SCHEMA,
            },
            store=False,
        )
        output_text = (interaction.output_text or "").strip()
        if not output_text:
            return jsonify({"error": "No care plan was returned. Please try again."}), 502
        return jsonify({"plan": json.loads(output_text), "language": language})
    except Exception as exc:
        return jsonify({"error": f"Could not process the note: {exc}"}), 500


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=3000, debug=True)