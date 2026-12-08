"use strict";

(() => {
  const FIVE_PHASES = [
    { id: "analyze", label: "Phân tích" },
    { id: "translate", label: "Dịch" },
    { id: "cast", label: "Gán giọng" },
    { id: "render", label: "Tạo audio" },
    { id: "merge", label: "Ghép audio" },
  ];

  function buildSteps(doneCount) {
    return FIVE_PHASES.map((phase, idx) => ({
      id: phase.id,
      label: phase.label,
      status: idx < doneCount ? "done" : (idx === doneCount ? "active" : "pending"),
    }));
  }

  function initCaseMode(caseName) {
    const caseRoot = document.getElementById("case-root");
    const galleryRoot = document.getElementById("gallery-root");
    const stage = document.getElementById("stage");
    if (!caseRoot || !galleryRoot || !stage) return;

    galleryRoot.hidden = true;
    caseRoot.hidden = false;
    stage.textContent = "";
    stage.classList.remove("case-wide");

    if (caseName === "button") {
      stage.innerHTML =
        '<sakuga-button id="case-button" variant="primary"><button type="button">Generate Output</button></sakuga-button>';
      return;
    }

    if (caseName === "select") {
      stage.innerHTML =
        '<sakuga-select id="case-select" name="voice" label="Giọng đọc">' +
          '<option value="narrator" selected>Người kể chuyện (Nam trầm)</option>' +
          '<option value="heroine">Linh Đan (Nữ trẻ)</option>' +
          '<option value="mentor">Sư phụ (Nam già)</option>' +
        '</sakuga-select>';
      return;
    }

    if (caseName === "toggle") {
      stage.innerHTML =
        '<sakuga-toggle id="case-toggle" name="sse" label="Nhận phản hồi từng phần (SSE)"></sakuga-toggle>';
      return;
    }

    if (caseName === "checkbox") {
      stage.innerHTML =
        '<sakuga-checkbox id="case-checkbox" name="include" label="Gộp vào MP3 cuối"></sakuga-checkbox>';
      return;
    }

    if (caseName === "slider") {
      stage.innerHTML =
        '<sakuga-slider id="case-slider" min="0" max="100" value="20" unit="%" label="Âm lượng"></sakuga-slider>';
      return;
    }

    if (caseName === "progress") {
      stage.classList.add("case-wide");
      stage.innerHTML =
        '<sakuga-progress id="case-progress" mode="steps" label="Tiến trình 5 bước"></sakuga-progress>';
      const prog = document.getElementById("case-progress");
      if (prog && typeof prog.update === "function") {
        prog.update({ runKey: "case-run-1", steps: buildSteps(2) }, { live: false });
      }
      window.__advanceCaseProgress = () => {
        if (prog && typeof prog.update === "function") {
          prog.update({ runKey: "case-run-1", steps: buildSteps(3) }, { live: true });
        }
      };
      return;
    }

    if (caseName === "input") {
      stage.innerHTML =
        '<sakuga-input id="case-input" name="model" label="Tên mô hình" placeholder="gpt-4o-mini"></sakuga-input>';
      return;
    }

    if (caseName === "toast") {
      stage.classList.add("case-wide");
      stage.innerHTML = '<sakuga-toast id="case-toast"></sakuga-toast>';
      window.__showCaseToast = () => {
        const t = document.getElementById("case-toast");
        if (t && typeof t.show === "function") {
          t.show("Đã nhập tập 1 thành công (18 câu thoại).", { tone: "success" });
        }
      };
      return;
    }

    if (caseName === "tabs") {
      stage.classList.add("case-wide");
      stage.innerHTML =
        '<sakuga-tabs id="case-tabs" value="ai">' +
          '<button type="button" role="tab" slot="tab" data-tab="ai" aria-controls="case-panel-ai">Kết nối AI</button>' +
          '<button type="button" role="tab" slot="tab" data-tab="tts" aria-controls="case-panel-tts">Giọng đọc &amp; FFmpeg</button>' +
          '<button type="button" role="tab" slot="tab" data-tab="token" aria-controls="case-panel-token">Trạng thái &amp; Token</button>' +
          '<section id="case-panel-ai" role="tabpanel" data-panel="ai">Cấu hình máy chủ AI cục bộ và mô hình.</section>' +
          '<section id="case-panel-tts" role="tabpanel" data-panel="tts" hidden>Cấu hình bộ đọc VieNeu, Kokoro và FFmpeg.</section>' +
          '<section id="case-panel-token" role="tabpanel" data-panel="token" hidden>Thống kê token vào/ra theo từng bước.</section>' +
        '</sakuga-tabs>';
    }
  }

  function initGalleryMode() {
    const stepsProg = document.getElementById("demo-steps-progress");
    const linearProg = document.getElementById("demo-linear-progress");
    const toast = document.getElementById("demo-toast");
    let doneCount = 2;

    if (stepsProg && typeof stepsProg.update === "function") {
      stepsProg.update({ runKey: "demo-run-1", steps: buildSteps(doneCount) }, { live: false });
      stepsProg.addEventListener("sakuga:done", (e) => {
        const d = e.detail || {};
        if (toast && typeof toast.show === "function") {
          const msg = d.scope === "run"
            ? "Hoàn tất cả 5 bước xử lý sách nói!"
            : `Hoàn tất bước: ${d.phaseId}`;
          toast.show(msg, { tone: "success", durationMs: 3200 });
        }
      });
    }

    const stepAdvanceBtn = document.getElementById("step-advance-native");
    if (stepAdvanceBtn && stepsProg) {
      stepAdvanceBtn.addEventListener("click", () => {
        if (doneCount >= FIVE_PHASES.length) {
          doneCount = 0;
          stepsProg.update({ runKey: `demo-run-${Date.now()}`, steps: buildSteps(doneCount) }, { live: false });
          return;
        }
        doneCount += 1;
        const complete = doneCount >= FIVE_PHASES.length;
        stepsProg.update(
          { runKey: stepsProg._lastRunKey || "demo-run-1", steps: buildSteps(doneCount), complete },
          { live: true }
        );
        if (linearProg && typeof linearProg.update === "function") {
          linearProg.update(
            { runKey: "demo-linear-1", value: Math.round((doneCount / FIVE_PHASES.length) * 100), max: 100, complete },
            { live: true }
          );
        }
      });
    }

    const toastPingBtn = document.getElementById("toast-ping-native");
    if (toastPingBtn && toast) {
      toastPingBtn.addEventListener("click", () => {
        toast.show("Đã lưu tiến độ chương 1 vào thư viện cục bộ.", { tone: "success", durationMs: 3000 });
      });
    }

    // 390px container-query toggle
    const toggle390 = document.getElementById("toggle-390-native");
    const frame = document.getElementById("demo-viewport-frame");
    if (toggle390 && frame) {
      toggle390.addEventListener("click", () => {
        const on = !frame.classList.contains("is-mobile-preview");
        frame.classList.toggle("is-mobile-preview", on);
        toggle390.setAttribute("aria-pressed", String(on));
        toggle390.textContent = on ? "Xem toàn màn hình" : "Xem 390px";
      });
    }

    // Modal <dialog>
    const openModalBtn = document.getElementById("open-modal-native");
    const dialog = document.getElementById("demo-settings-dialog");
    const closeModalBtn = document.getElementById("modal-close-native");
    const saveModalBtn = document.getElementById("modal-save-native");
    if (openModalBtn && dialog) {
      openModalBtn.addEventListener("click", () => {
        if (!dialog.open && typeof dialog.showModal === "function") dialog.showModal();
      });
    }
    if (closeModalBtn && dialog) {
      closeModalBtn.addEventListener("click", () => dialog.close());
    }
    if (saveModalBtn && dialog) {
      saveModalBtn.addEventListener("click", () => {
        if (toast && typeof toast.show === "function") {
          toast.show("Đã cập nhật cấu hình từ hộp thoại.", { tone: "info", durationMs: 2500 });
        }
      });
    }

    // FormData submit/reset lab
    const form = document.getElementById("demo-form");
    const formOut = document.getElementById("form-output");
    if (form && formOut) {
      form.addEventListener("submit", (e) => {
        e.preventDefault();
        const fd = new FormData(form, e.submitter || undefined);
        const obj = {};
        for (const [k, v] of fd.entries()) {
          obj[k] = v;
        }
        formOut.textContent = JSON.stringify(obj, null, 2);
      });
      form.addEventListener("reset", () => {
        setTimeout(() => {
          const fd = new FormData(form);
          const obj = {};
          for (const [k, v] of fd.entries()) obj[k] = v;
          formOut.textContent = "RESET: " + JSON.stringify(obj);
        }, 0);
      });
    }

    // 500-control idle stress harness
    const mount500Btn = document.getElementById("mount-500-native");
    const stressHost = document.getElementById("stress-500-host");
    const stressCount = document.getElementById("stress-count");
    let mounted500 = false;

    function setStressMounted(shouldMount) {
      if (!stressHost || !stressCount) return;
      mounted500 = Boolean(shouldMount);
      stressHost.textContent = "";
      if (!mounted500) {
        stressCount.textContent = "0 control";
        if (mount500Btn) mount500Btn.textContent = "Gắn 500 control";
        return;
      }
      const frag = document.createDocumentFragment();
      for (let i = 0; i < 500; i += 1) {
        let el;
        const kind = i % 5;
        if (kind === 0) {
          el = document.createElement("sakuga-checkbox");
          el.setAttribute("label", `#${i + 1}`);
        } else if (kind === 1) {
          el = document.createElement("sakuga-toggle");
          el.setAttribute("label", `T${i + 1}`);
        } else if (kind === 2) {
          el = document.createElement("sakuga-button");
          el.setAttribute("size", "sm");
          el.textContent = `B${i + 1}`;
        } else if (kind === 3) {
          el = document.createElement("sakuga-select");
          el.setAttribute("label", `S${i + 1}`);
          const opt = document.createElement("option");
          opt.value = "a";
          opt.textContent = `V${i + 1}`;
          el.appendChild(opt);
        } else {
          el = document.createElement("sakuga-input");
          el.setAttribute("placeholder", `I${i + 1}`);
        }
        frag.appendChild(el);
      }
      stressHost.appendChild(frag);
      stressCount.textContent = "500 control";
      if (mount500Btn) mount500Btn.textContent = "Gỡ 500 control";
    }

    if (mount500Btn) {
      mount500Btn.addEventListener("click", () => {
        const tabs = document.getElementById("demo-tabs");
        if (tabs && !mounted500) tabs.value = "formlab";
        setStressMounted(!mounted500);
      });
    }
    window.__mountStress500 = () => setStressMounted(true);
    window.__unmountStress500 = () => setStressMounted(false);
  }

  document.addEventListener("DOMContentLoaded", () => {
    const params = new URLSearchParams(window.location.search);
    const caseName = (params.get("case") || "").trim().toLowerCase();
    if (caseName) {
      initCaseMode(caseName);
    } else {
      initGalleryMode();
    }
  });
})();
