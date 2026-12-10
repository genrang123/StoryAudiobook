import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { safeFlushSync } from "./shadowAdapter.jsx";

const FIVE_PHASES = Object.freeze([
  { id: "analyze", label: "Phân tích" },
  { id: "translate", label: "Dịch" },
  { id: "cast", label: "Gán giọng" },
  { id: "render", label: "Tạo audio" },
  { id: "merge", label: "Ghép audio" },
]);

const WIDE_CASES = new Set(["progress", "toast", "tabs"]);
const STRESS_INDICES = Array.from({ length: 500 }, (_, i) => i);

function buildSteps(doneCount) {
  return FIVE_PHASES.map((phase, idx) => ({
    id: phase.id,
    label: phase.label,
    status: idx < doneCount ? "done" : idx === doneCount ? "active" : "pending",
  }));
}

function readCaseParam(explicitCaseName) {
  if (typeof explicitCaseName === "string") {
    return explicitCaseName.trim().toLowerCase();
  }
  if (typeof window === "undefined" || !window.location) {
    return "";
  }
  const params = new URLSearchParams(window.location.search || "");
  return (params.get("case") || "").trim().toLowerCase();
}

function DemoCaseStage({ caseName }) {
  const progressRef = useRef(null);
  const toastRef = useRef(null);

  useLayoutEffect(() => {
    if (caseName === "progress") {
      const prog = progressRef.current;
      if (prog && typeof prog.update === "function") {
        prog.update({ runKey: "case-run-1", steps: buildSteps(2) }, { live: false });
      }
      window.__advanceCaseProgress = () => {
        const el = progressRef.current;
        if (el && typeof el.update === "function") {
          el.update({ runKey: "case-run-1", steps: buildSteps(3) }, { live: true });
        }
      };
      return () => {
        delete window.__advanceCaseProgress;
      };
    }

    if (caseName === "toast") {
      window.__showCaseToast = () => {
        const t = toastRef.current;
        if (t && typeof t.show === "function") {
          t.show("Đã nhập tập 1 thành công (18 câu thoại).", { tone: "success" });
        }
      };
      return () => {
        delete window.__showCaseToast;
      };
    }

    return undefined;
  }, [caseName]);

  const stageClass = WIDE_CASES.has(caseName) ? "case-stage case-wide" : "case-stage";

  return (
    <div id="case-root" className="case-root">
      <div id="stage" className={stageClass}>
        {caseName === "button" ? (
          <sakuga-button id="case-button" variant="primary">
            <button type="button">Generate Output</button>
          </sakuga-button>
        ) : null}

        {caseName === "select" ? (
          <sakuga-select id="case-select" name="voice" label="Giọng đọc" value="narrator">
            <option value="narrator">Người kể chuyện (Nam trầm)</option>
            <option value="heroine">Linh Đan (Nữ trẻ)</option>
            <option value="mentor">Sư phụ (Nam già)</option>
          </sakuga-select>
        ) : null}

        {caseName === "toggle" ? (
          <sakuga-toggle
            id="case-toggle"
            name="sse"
            label="Nhận phản hồi từng phần (SSE)"
          />
        ) : null}

        {caseName === "checkbox" ? (
          <sakuga-checkbox
            id="case-checkbox"
            name="include"
            label="Gộp vào MP3 cuối"
          />
        ) : null}

        {caseName === "slider" ? (
          <sakuga-slider
            id="case-slider"
            min="0"
            max="100"
            value="20"
            unit="%"
            label="Âm lượng"
          />
        ) : null}

        {caseName === "progress" ? (
          <sakuga-progress
            id="case-progress"
            mode="steps"
            label="Tiến trình 5 bước"
            ref={progressRef}
          />
        ) : null}

        {caseName === "input" ? (
          <sakuga-input
            id="case-input"
            name="model"
            label="Tên mô hình"
            placeholder="gpt-4o-mini"
          />
        ) : null}

        {caseName === "toast" ? <sakuga-toast id="case-toast" ref={toastRef} /> : null}

        {caseName === "tabs" ? (
          <sakuga-tabs id="case-tabs" value="ai">
            <button type="button" role="tab" slot="tab" data-tab="ai" aria-controls="case-panel-ai">
              Kết nối AI
            </button>
            <button type="button" role="tab" slot="tab" data-tab="tts" aria-controls="case-panel-tts">
              Giọng đọc &amp; FFmpeg
            </button>
            <button type="button" role="tab" slot="tab" data-tab="token" aria-controls="case-panel-token">
              Trạng thái &amp; Token
            </button>
            <section id="case-panel-ai" role="tabpanel" data-panel="ai">
              Cấu hình máy chủ AI cục bộ và mô hình.
            </section>
            <section id="case-panel-tts" role="tabpanel" data-panel="tts" hidden>
              Cấu hình bộ đọc VieNeu, Kokoro và FFmpeg.
            </section>
            <section id="case-panel-token" role="tabpanel" data-panel="token" hidden>
              Thống kê token vào/ra theo từng bước.
            </section>
          </sakuga-tabs>
        ) : null}
      </div>
    </div>
  );
}

function DemoFormLab() {
  const formRef = useRef(null);
  const resetTimerRef = useRef(null);
  const [formOutput, setFormOutput] = useState("");

  useEffect(() => {
    return () => {
      if (resetTimerRef.current) {
        clearTimeout(resetTimerRef.current);
        resetTimerRef.current = null;
      }
    };
  }, []);

  const handleSubmit = useCallback((e) => {
    e.preventDefault();
    const form = formRef.current;
    if (!form) return;
    const submitter = e.nativeEvent?.submitter || e.submitter || undefined;
    const fd = new FormData(form, submitter);
    const obj = {};
    for (const [k, v] of fd.entries()) {
      obj[k] = v;
    }
    safeFlushSync(() => setFormOutput(JSON.stringify(obj, null, 2)));
  }, []);

  const handleReset = useCallback(() => {
    if (resetTimerRef.current) clearTimeout(resetTimerRef.current);
    resetTimerRef.current = setTimeout(() => {
      resetTimerRef.current = null;
      const form = formRef.current;
      if (!form) return;
      const fd = new FormData(form);
      const obj = {};
      for (const [k, v] of fd.entries()) {
        obj[k] = v;
      }
      safeFlushSync(() => setFormOutput(`RESET: ${JSON.stringify(obj)}`));
    }, 0);
  }, []);

  return (
    <form id="demo-form" className="demo-form" ref={formRef} onSubmit={handleSubmit} onReset={handleReset}>
      <div className="form-row-2">
        <sakuga-input
          id="f-title"
          name="title"
          label="Tên dự án"
          value="Truyện Sakuga"
          required
        />
        <sakuga-select id="f-engine" name="engine" label="Bộ đọc TTS" value="vieneu">
          <option value="vieneu">VieNeu Turbo</option>
          <option value="kokoro">Kokoro ONNX</option>
          <option value="omnivoice">OmniVoice</option>
        </sakuga-select>
      </div>
      <div className="form-row-checks">
        <sakuga-toggle id="f-sse" name="sse" value="enabled" checked label="Phản hồi SSE" />
        <sakuga-checkbox id="f-merge" name="merge_mp3" value="yes" checked label="Tự động ghép MP3" />
        <sakuga-checkbox id="f-unchecked" name="unchecked_flag" value="yes" label="Mục chưa chọn" />
        <sakuga-checkbox
          id="f-disabled"
          name="disabled_flag"
          value="yes"
          checked
          disabled
          label="Mục bị khoá"
        />
      </div>
      <div className="form-row-slider">
        <sakuga-slider
          id="f-speed"
          name="gain"
          min="0"
          max="100"
          value="40"
          unit="%"
          label="Âm lượng xuất"
        />
      </div>
      <div className="form-actions">
        <sakuga-button id="f-submit-btn" variant="primary">
          <button type="submit" name="intent" value="save">
            Lưu biểu mẫu
          </button>
        </sakuga-button>
        <sakuga-button id="f-reset-btn" variant="secondary">
          <button type="reset">Đặt lại</button>
        </sakuga-button>
      </div>
      <pre id="form-output" className="form-output" aria-live="polite">
        {formOutput}
      </pre>
    </form>
  );
}

function DemoStressBox({ mounted }) {
  return (
    <div className="stress-box">
      <div className="card-row">
        <strong>Kiểm tải 500 control (0 idle RAF)</strong>
        <span id="stress-count" className="muted-tag">
          {mounted ? "500 control" : "0 control"}
        </span>
      </div>
      <div id="stress-500-host" className="stress-grid">
        {mounted
          ? STRESS_INDICES.map((i) => {
              const kind = i % 5;
              if (kind === 0) {
                return <sakuga-checkbox key={`cb-${i}`} label={`#${i + 1}`} />;
              }
              if (kind === 1) {
                return <sakuga-toggle key={`tg-${i}`} label={`T${i + 1}`} />;
              }
              if (kind === 2) {
                return (
                  <sakuga-button key={`btn-${i}`} size="sm">
                    {`B${i + 1}`}
                  </sakuga-button>
                );
              }
              if (kind === 3) {
                return (
                  <sakuga-select key={`sel-${i}`} label={`S${i + 1}`}>
                    <option value="a">{`V${i + 1}`}</option>
                  </sakuga-select>
                );
              }
              return <sakuga-input key={`in-${i}`} placeholder={`I${i + 1}`} />;
            })
          : null}
      </div>
    </div>
  );
}

function DemoGallery() {
  const [isMobilePreview, setIsMobilePreview] = useState(false);
  const [stressMounted, setStressMounted] = useState(false);

  const stepsProgRef = useRef(null);
  const linearProgRef = useRef(null);
  const toastRef = useRef(null);
  const tabsRef = useRef(null);
  const dialogRef = useRef(null);
  const doneCountRef = useRef(2);

  useLayoutEffect(() => {
    const stepsProg = stepsProgRef.current;
    if (!stepsProg || typeof stepsProg.update !== "function") return undefined;

    stepsProg.update({ runKey: "demo-run-1", steps: buildSteps(doneCountRef.current) }, { live: false });

    const onDone = (e) => {
      const d = e.detail || {};
      const toast = toastRef.current;
      if (toast && typeof toast.show === "function") {
        const msg =
          d.scope === "run" ? "Hoàn tất cả 5 bước xử lý sách nói!" : `Hoàn tất bước: ${d.phaseId}`;
        toast.show(msg, { tone: "success", durationMs: 3200 });
      }
    };

    stepsProg.addEventListener("sakuga:done", onDone);
    return () => {
      stepsProg.removeEventListener("sakuga:done", onDone);
    };
  }, []);

  useEffect(() => {
    window.__mountStress500 = () => {
      safeFlushSync(() => setStressMounted(true));
    };
    window.__unmountStress500 = () => {
      safeFlushSync(() => setStressMounted(false));
    };
    return () => {
      delete window.__mountStress500;
      delete window.__unmountStress500;
    };
  }, []);

  const handleAdvanceStep = useCallback(() => {
    const stepsProg = stepsProgRef.current;
    const linearProg = linearProgRef.current;
    if (!stepsProg || typeof stepsProg.update !== "function") return;

    if (doneCountRef.current >= FIVE_PHASES.length) {
      doneCountRef.current = 0;
      stepsProg.update(
        { runKey: `demo-run-${Date.now()}`, steps: buildSteps(doneCountRef.current) },
        { live: false }
      );
      return;
    }

    doneCountRef.current += 1;
    const complete = doneCountRef.current >= FIVE_PHASES.length;
    stepsProg.update(
      {
        runKey: stepsProg._lastRunKey || "demo-run-1",
        steps: buildSteps(doneCountRef.current),
        complete,
      },
      { live: true }
    );
    if (linearProg && typeof linearProg.update === "function") {
      linearProg.update(
        {
          runKey: "demo-linear-1",
          value: Math.round((doneCountRef.current / FIVE_PHASES.length) * 100),
          max: 100,
          complete,
        },
        { live: true }
      );
    }
  }, []);

  const handleToastPing = useCallback(() => {
    const toast = toastRef.current;
    if (toast && typeof toast.show === "function") {
      toast.show("Đã lưu tiến độ chương 1 vào thư viện cục bộ.", {
        tone: "success",
        durationMs: 3000,
      });
    }
  }, []);

  const handleToggle390 = useCallback(() => {
    setIsMobilePreview((prev) => !prev);
  }, []);

  const handleToggleStress = useCallback(() => {
    const next = !stressMounted;
    if (next && tabsRef.current) {
      tabsRef.current.value = "formlab";
    }
    safeFlushSync(() => setStressMounted(next));
  }, [stressMounted]);

  const handleOpenModal = useCallback(() => {
    const dialog = dialogRef.current;
    if (dialog && !dialog.open && typeof dialog.showModal === "function") {
      dialog.showModal();
    }
  }, []);

  const handleCloseModal = useCallback(() => {
    const dialog = dialogRef.current;
    if (dialog && typeof dialog.close === "function") {
      dialog.close();
    }
  }, []);

  const handleSaveModal = useCallback(() => {
    const toast = toastRef.current;
    if (toast && typeof toast.show === "function") {
      toast.show("Đã cập nhật cấu hình từ hộp thoại.", { tone: "info", durationMs: 2500 });
    }
  }, []);

  return (
    <>
      <div id="case-root" className="case-root" hidden>
        <div id="stage" className="case-stage" />
      </div>

      <div id="gallery-root" className="gallery-root">
        <header className="demo-topbar">
          <div className="demo-topbar-brand">
            <span className="demo-dot" aria-hidden="true" />
            <h1>StoryAudiobook Sakuga UI Kit</h1>
            <span className="sk-badge">Active</span>
          </div>
          <div className="demo-topbar-actions">
            <sakuga-button id="btn-toggle-390" variant="secondary" size="sm">
              <button
                type="button"
                id="toggle-390-native"
                aria-pressed={String(isMobilePreview)}
                onClick={handleToggle390}
              >
                {isMobilePreview ? "Xem toàn màn hình" : "Xem 390px"}
              </button>
            </sakuga-button>
            <sakuga-button id="btn-open-modal" variant="secondary" size="sm">
              <button type="button" id="open-modal-native" onClick={handleOpenModal}>
                Cài đặt (Modal)
              </button>
            </sakuga-button>
            <sakuga-button id="btn-mount-500" variant="secondary" size="sm">
              <button type="button" id="mount-500-native" onClick={handleToggleStress}>
                {stressMounted ? "Gỡ 500 control" : "Gắn 500 control"}
              </button>
            </sakuga-button>
          </div>
        </header>

        <div
          id="demo-viewport-frame"
          className={isMobilePreview ? "demo-viewport-frame is-mobile-preview" : "demo-viewport-frame"}
        >
          <div className="studio-shell">
            <aside className="studio-rail" aria-label="Điều hướng">
              <div className="rail-brand" title="StoryAudiobook">
                SA
              </div>
              <nav className="rail-nav">
                <button type="button" className="rail-item is-active" aria-current="page" aria-label="Studio">
                  S
                </button>
                <button type="button" className="rail-item" aria-label="Giọng đọc">
                  V
                </button>
                <button type="button" className="rail-item" aria-label="Xuất file">
                  E
                </button>
              </nav>
            </aside>

            <aside className="studio-sidebar" aria-label="Danh sách chương">
              <div className="panel-head">
                <h2>Tập 1 — Chương</h2>
                <span className="muted-tag">5 bước</span>
              </div>
              <div className="sidebar-filter">
                <sakuga-input
                  id="demo-chapter-search"
                  name="search"
                  placeholder="Tìm chương..."
                  label="Tìm chương"
                />
              </div>
              <ul className="chapter-list">
                <li className="chapter-item is-selected">
                  <span className="chapter-idx">01</span>
                  <div className="chapter-meta">
                    <strong>Khởi hành lúc bình minh</strong>
                    <span>18 câu thoại · Đã gán giọng</span>
                  </div>
                </li>
                <li className="chapter-item">
                  <span className="chapter-idx">02</span>
                  <div className="chapter-meta">
                    <strong>Học viện trên mây</strong>
                    <span>24 câu thoại · Đang dịch</span>
                  </div>
                </li>
                <li className="chapter-item">
                  <span className="chapter-idx">03</span>
                  <div className="chapter-meta">
                    <strong>Lời hẹn mùa thu</strong>
                    <span>15 câu thoại · Chờ tạo audio</span>
                  </div>
                </li>
              </ul>
            </aside>

            <main className="studio-main">
              <section className="card pipeline-card" aria-label="Tiến trình 5 bước">
                <div className="card-row">
                  <h2>Tiến trình 5 bước</h2>
                  <div className="card-actions">
                    <sakuga-button id="btn-step-advance" variant="secondary" size="sm">
                      <button type="button" id="step-advance-native" onClick={handleAdvanceStep}>
                        Hoàn tất bước kế
                      </button>
                    </sakuga-button>
                    <sakuga-button id="btn-toast-ping" variant="ghost" size="sm">
                      <button type="button" id="toast-ping-native" onClick={handleToastPing}>
                        Hiện thông báo
                      </button>
                    </sakuga-button>
                  </div>
                </div>
                <sakuga-progress
                  id="demo-steps-progress"
                  mode="steps"
                  label="Tiến trình 5 bước"
                  ref={stepsProgRef}
                />
                <sakuga-toast id="demo-toast" ref={toastRef} />
              </section>

              <section className="card workspace-card" aria-label="Kịch bản lời thoại">
                <sakuga-tabs id="demo-tabs" value="dialogue" ref={tabsRef}>
                  <button
                    type="button"
                    role="tab"
                    slot="tab"
                    data-tab="dialogue"
                    aria-controls="panel-dialogue"
                  >
                    Lời thoại
                  </button>
                  <button
                    type="button"
                    role="tab"
                    slot="tab"
                    data-tab="glossary"
                    aria-controls="panel-glossary"
                  >
                    Từ điển &amp; Nhân vật
                  </button>
                  <button
                    type="button"
                    role="tab"
                    slot="tab"
                    data-tab="formlab"
                    aria-controls="panel-formlab"
                  >
                    Biểu mẫu &amp; 500 Control
                  </button>

                  <section id="panel-dialogue" role="tabpanel" data-panel="dialogue" className="tab-panel">
                    <div className="line-card">
                      <div className="line-head">
                        <sakuga-checkbox
                          id="line-cb-1"
                          name="line_1"
                          checked
                          label="Câu #1 — Người kể chuyện"
                        />
                        <div className="line-tools">
                          <sakuga-select
                            id="line-voice-1"
                            name="voice_1"
                            label="Giọng đọc câu 1"
                            value="narrator"
                          >
                            <option value="narrator">Người kể chuyện (Nam trầm)</option>
                            <option value="heroine">Linh Đan (Nữ trẻ)</option>
                            <option value="mentor">Sư phụ (Nam già)</option>
                          </sakuga-select>
                          <sakuga-button variant="secondary" size="sm">
                            <button type="button">Assign</button>
                          </sakuga-button>
                        </div>
                      </div>
                      <p className="line-text">
                        Ánh nắng sớm xuyên qua khung cửa sổ gỗ, đánh thức cả khu thư viện yên tĩnh.
                      </p>
                    </div>

                    <div className="line-card">
                      <div className="line-head">
                        <sakuga-checkbox id="line-cb-2" name="line_2" label="Câu #2 — Linh Đan" />
                        <div className="line-tools">
                          <sakuga-select
                            id="line-voice-2"
                            name="voice_2"
                            label="Giọng đọc câu 2"
                            value="heroine"
                          >
                            <option value="narrator">Người kể chuyện (Nam trầm)</option>
                            <option value="heroine">Linh Đan (Nữ trẻ)</option>
                            <option value="mentor">Sư phụ (Nam già)</option>
                          </sakuga-select>
                          <sakuga-button variant="ghost" size="sm">
                            <button type="button">View details</button>
                          </sakuga-button>
                        </div>
                      </div>
                      <p className="line-text">
                        “Cuốn sách này vẫn còn nguyên trang ghi chú cuối cùng!”
                      </p>
                    </div>
                  </section>

                  <section id="panel-glossary" role="tabpanel" data-panel="glossary" className="tab-panel" hidden>
                    <div className="glossary-grid">
                      <sakuga-input
                        id="glossary-term"
                        name="term"
                        label="Thuật ngữ gốc"
                        value="Học viện Mây"
                      />
                      <sakuga-input
                        id="glossary-reading"
                        name="reading"
                        label="Cách đọc TTS"
                        placeholder="Nhập phiên âm gợi ý..."
                      />
                    </div>
                  </section>

                  <section id="panel-formlab" role="tabpanel" data-panel="formlab" className="tab-panel" hidden>
                    <DemoFormLab />
                    <DemoStressBox mounted={stressMounted} />
                  </section>
                </sakuga-tabs>
              </section>

              <section className="card dock-card" aria-label="Thanh phát sóng âm">
                <div className="dock-left">
                  <sakuga-button variant="icon" sfx="none">
                    <button type="button" aria-label="Tua lùi 15 giây">
                      -15
                    </button>
                  </sakuga-button>
                  <sakuga-button variant="primary" size="sm" sfx="none">
                    <button type="button" aria-label="Phát thử">
                      ▶ Phát
                    </button>
                  </sakuga-button>
                  <sakuga-button variant="icon" sfx="none">
                    <button type="button" aria-label="Tua tới 15 giây">
                      +15
                    </button>
                  </sakuga-button>
                </div>
                <div className="waveform-mock" aria-hidden="true">
                  <span className="wf-bar is-active" />
                  <span className="wf-bar is-active" />
                  <span className="wf-bar is-active" />
                  <span className="wf-bar is-active" />
                  <span className="wf-bar is-active" />
                  <span className="wf-bar" />
                  <span className="wf-bar" />
                  <span className="wf-bar" />
                  <span className="wf-bar" />
                  <span className="wf-bar" />
                  <span className="wf-bar" />
                  <span className="wf-bar" />
                </div>
                <div className="dock-right">
                  <sakuga-slider
                    id="demo-dock-slider"
                    min="0"
                    max="100"
                    value="35"
                    unit="%"
                    label="Âm lượng dock"
                    sfx="none"
                  />
                </div>
              </section>
            </main>

            <aside className="studio-inspector" aria-label="Xuất bản và giọng đọc">
              <section className="card inspector-card">
                <h2>Xuất bản</h2>
                <div className="stack-v">
                  <sakuga-button id="btn-generate" variant="primary" size="lg">
                    <button type="button" id="generate-native">
                      Generate Output
                    </button>
                  </sakuga-button>
                  <sakuga-button id="btn-export" variant="secondary">
                    <a href="#export-preview" download="chapter-01.mp3">
                      Export Final Output
                    </a>
                  </sakuga-button>
                  <sakuga-progress
                    id="demo-linear-progress"
                    mode="linear"
                    value="64"
                    max="100"
                    label="Tiến độ tạo audio"
                    ref={linearProgRef}
                  />
                </div>
              </section>

              <section className="card inspector-card">
                <div className="card-row">
                  <h2>Active Voices</h2>
                  <span className="sk-badge">Active</span>
                </div>
                <div className="stack-v">
                  <sakuga-toggle
                    id="demo-auto-assign"
                    name="auto_assign"
                    checked
                    label="Tự động gán giọng mới"
                  />
                  <sakuga-button variant="danger" size="sm">
                    <button type="button">Xoá bản nháp</button>
                  </sakuga-button>
                </div>
              </section>
            </aside>
          </div>
        </div>
      </div>

      <dialog
        id="demo-settings-dialog"
        className="demo-dialog"
        aria-labelledby="demo-dialog-title"
        ref={dialogRef}
      >
        <div className="demo-dialog-inner">
          <header className="demo-dialog-head">
            <h2 id="demo-dialog-title">Cài đặt hệ thống</h2>
            <sakuga-button id="modal-close-btn" variant="ghost" size="sm">
              <button type="button" id="modal-close-native" onClick={handleCloseModal}>
                Đóng
              </button>
            </sakuga-button>
          </header>
          <div className="demo-dialog-body">
            <sakuga-select id="modal-voice-select" name="modal_voice" label="Chọn giọng mặc định">
              <option value="vieneu-a">VieNeu Nam Trầm</option>
              <option value="vieneu-b">VieNeu Nữ Dịu</option>
              <option value="kokoro-a">Kokoro Studio</option>
            </sakuga-select>
            <sakuga-toggle id="modal-toggle" name="modal_sse" label="Bật xem trước tức thì" />
            <sakuga-input
              id="modal-endpoint"
              name="endpoint"
              type="url"
              label="Máy chủ AI"
              value="http://127.0.0.1:8080/v1"
            />
          </div>
          <footer className="demo-dialog-foot">
            <sakuga-button id="modal-save-btn" variant="primary">
              <button type="button" id="modal-save-native" onClick={handleSaveModal}>
                Lưu cấu hình
              </button>
            </sakuga-button>
          </footer>
        </div>
      </dialog>
    </>
  );
}

/**
 * React page reproducing /assets/components/demo.html (both full Studio UI kit gallery
 * and `?case=<control>` single-control look.mjs capture stage).
 */
export function StudioControlsDemo({ caseName: explicitCaseName } = {}) {
  const caseName = useMemo(() => readCaseParam(explicitCaseName), [explicitCaseName]);
  if (caseName) {
    return <DemoCaseStage caseName={caseName} />;
  }
  return <DemoGallery />;
}
