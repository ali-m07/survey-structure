import { useTranslation } from "react-i18next";
import { CSSProperties, useEffect, useId, useState } from "react";
export default function SurveyScene({
  compact = false,
}: {
  compact?: boolean;
}) {
  const { t, i18n } = useTranslation("scene");
  const secondLanguage = i18n.language.startsWith("en") ? "fa" : "en";
  const choices = t("scene.choices", { returnObjects: true }) as string[];
  const questionId = useId();
  // Start unpaused on the server and first client render so hydration matches;
  // the effect below applies the reduced-motion preference immediately after mount.
  const [paused, setPaused] = useState(false);
  useEffect(() => {
    const media = window.matchMedia("(prefers-reduced-motion: reduce)");
    const update = () => setPaused(media.matches);
    update();
    media.addEventListener("change", update);
    return () => media.removeEventListener("change", update);
  }, []);
  const [tilt, setTilt] = useState({ x: 0, y: 0 });
  const [answer, setAnswer] = useState<number | null>(null);
  return (
    <div
      className={`pn-scene ${compact ? "pn-scene-compact" : ""} ${paused ? "is-paused" : "is-playing"}`}
      onPointerMove={(e) => {
        if (paused || e.pointerType !== "mouse") return;
        const rect = e.currentTarget.getBoundingClientRect();
        setTilt({
          x: (e.clientX - rect.left) / rect.width - 0.5,
          y: (e.clientY - rect.top) / rect.height - 0.5,
        });
      }}
      onPointerLeave={() => setTilt({ x: 0, y: 0 })}
    >
      <div
        className="pn-scene-stage"
        style={
          {
            "--tilt-x": `${paused ? 0 : tilt.x * 9}deg`,
            "--tilt-y": `${paused ? 0 : -tilt.y * 7}deg`,
          } as CSSProperties
        }
      >
        <div className="pn-sheet pn-sheet-back" aria-hidden="true">
          <span>{t("scene.insights")}</span>
          <div className="pn-demo-bars">
            {[35, 65, 48, 86, 72].map((height, i) => (
              <i key={i} style={{ height: `${height}%` }} />
            ))}
          </div>
        </div>
        <div className="pn-sheet pn-sheet-middle" aria-hidden="true">
          <span>{t("scene.path")}</span>
          <div className="pn-branch">
            <i />
            <i />
            <i />
          </div>
        </div>
        <section
          className="pn-sheet pn-sheet-front"
          aria-label={t("scene.aria")}
        >
          <div className="pn-demo-top">
            <span>{t("scene.preview")}</span>
            <span>{t("scene.step")}</span>
          </div>
          <div className="pn-demo-progress">
            <i />
          </div>
          <h3>
            {t("scene.title")}
            <br />
            {t("scene.titleAccent")}
          </h3>
          <p id={questionId}>
            {t("scene.question")}
            <span className="block text-sm font-medium mt-1" dir="auto"
              lang={secondLanguage}>
              {t('scene.question', { lng: secondLanguage })}
            </span>
          </p>
          <div
            className="pn-demo-choices"
            role="radiogroup"
            aria-labelledby={questionId}
            style={{ flexWrap: "wrap" }}
          >
            {choices.map((label, i) => (
              <button
                key={label}
                type="button"
                role="radio"
                aria-checked={answer === i}
                tabIndex={(answer ?? 0) === i ? 0 : -1}
                style={{ minWidth: "max-content", paddingInline: 6 }}
                onClick={() => setAnswer(i)}
                onKeyDown={(event) => {
                  const rtl = getComputedStyle(event.currentTarget).direction === "rtl";
                  const steps: Record<string, number> = {
                    ArrowDown: 1,
                    ArrowUp: -1,
                    ArrowRight: rtl ? -1 : 1,
                    ArrowLeft: rtl ? 1 : -1,
                  };
                  const step = steps[event.key];
                  if (!step) return;
                  event.preventDefault();
                  const next = (i + step + choices.length) % choices.length;
                  setAnswer(next);
                  event.currentTarget.parentElement?.querySelectorAll("button")[next]?.focus();
                }}
                className={answer === i ? "is-selected" : ""}
              >
                <span className="pn-choice-circle" />
                {label}
              </button>
            ))}
          </div>
          <div className="pn-demo-bottom">
            <span aria-live="polite" style={{ overflowWrap: "anywhere" }}>
              {answer === null
                ? t("scene.try")
                : t("scene.selected", { answer: choices[answer] })}
            </span>
            <svg
              width="24"
              height="24"
              viewBox="0 0 24 24"
              fill="none"
              aria-hidden="true"
            >
              <path
                d="M18 12H6m6-6-6 6 6 6"
                stroke="currentColor"
                strokeWidth="1.5"
              />
            </svg>
          </div>
        </section>
        <div className="pn-orbit" aria-hidden="true">
          <div />
          <div />
          <div />
        </div>
      </div>
      <div className="pn-scene-controls">
        <p className="pn-scene-caption">{t("scene.caption")}</p>
        <button
          type="button"
          className="pn-motion-toggle"
          onClick={() => setPaused(!paused)}
          style={{ minHeight: 44 }}
        >
          {paused ? t("scene.play") : t("scene.pause")}
        </button>
      </div>
    </div>
  );
}
