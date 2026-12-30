import { useCallback, useEffect, useState } from "react";
import { useTranslation } from "react-i18next";
import { ApiError, apiClient, SURVEY_API } from "../services/api";
import { useAuth } from "../hooks/useAuth";
import { useLocale } from "../i18n/LocaleProvider";
import styles from "./QuestionComments.module.css";

export type CommentStatus = "open" | "resolved";

export type SurveyCommentItem = {
  id: number;
  question: number | null;
  question_text: string | null;
  revision: number | null;
  body: string;
  status: CommentStatus;
  parent: number | null;
  resolved_by_id: string | null;
  resolved_at: string | null;
  created_by_id: string;
  created_by_name: string;
  created_at: string;
  updated_at: string;
  replies: SurveyCommentItem[];
};

type CommentsPayload = {
  count: number;
  results: SurveyCommentItem[];
};

type RelativeUnit =
  | "year"
  | "month"
  | "week"
  | "day"
  | "hour"
  | "minute"
  | "second";

const RELATIVE_STEPS: [RelativeUnit, number][] = [
  ["year", 31536000000],
  ["month", 2592000000],
  ["week", 604800000],
  ["day", 86400000],
  ["hour", 3600000],
  ["minute", 60000],
];

function useTimeFormatters() {
  const { locale } = useLocale();
  const absolute = (value: string) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    try {
      return new Intl.DateTimeFormat(locale, {
        dateStyle: "medium",
        timeStyle: "short",
      }).format(date);
    } catch {
      return date.toLocaleString();
    }
  };
  const relative = (value: string) => {
    const date = new Date(value);
    if (Number.isNaN(date.getTime())) return value;
    const diff = date.getTime() - Date.now();
    try {
      const formatter = new Intl.RelativeTimeFormat(locale, { numeric: "auto" });
      for (const [unit, size] of RELATIVE_STEPS) {
        if (Math.abs(diff) >= size) {
          return formatter.format(Math.round(diff / size), unit);
        }
      }
      return formatter.format(Math.round(diff / 1000), "second");
    } catch {
      return absolute(value);
    }
  };
  return { absolute, relative };
}

export default function QuestionComments({
  surveyId,
  questionId,
  questionText,
  revision,
  canWrite,
  allowViewerComment = false,
}: {
  surveyId: number;
  questionId: number;
  questionText?: string;
  revision?: number;
  canWrite: boolean;
  allowViewerComment?: boolean;
}) {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const { user } = useAuth();
  const { absolute, relative } = useTimeFormatters();
  const [threads, setThreads] = useState<SurveyCommentItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [loadFailed, setLoadFailed] = useState(false);
  const [denied, setDenied] = useState(false);
  const [error, setError] = useState("");
  const [body, setBody] = useState("");
  const [posting, setPosting] = useState(false);
  const [replyTo, setReplyTo] = useState<number | null>(null);
  const [replyBody, setReplyBody] = useState("");
  const [replying, setReplying] = useState(false);
  const [busyId, setBusyId] = useState<number | null>(null);
  const [refreshKey, setRefreshKey] = useState(0);

  const canComment = canWrite || allowViewerComment === true;
  const currentUserId = user ? String(user.id) : null;

  const load = useCallback(async () => {
    setLoading(true);
    setLoadFailed(false);
    setDenied(false);
    try {
      const data = await apiClient.get<CommentsPayload>(
        `${SURVEY_API}/surveys/${surveyId}/comments/?question=${questionId}`,
      );
      setThreads(Array.isArray(data?.results) ? data.results : []);
    } catch (e) {
      setThreads([]);
      if (e instanceof ApiError && e.status === 403) setDenied(true);
      else setLoadFailed(true);
    } finally {
      setLoading(false);
    }
  }, [surveyId, questionId]);

  useEffect(() => {
    void load();
  }, [load, refreshKey]);

  useEffect(() => {
    setBody("");
    setReplyTo(null);
    setReplyBody("");
    setError("");
  }, [surveyId, questionId]);

  const failureMessage = (e: unknown, fallback: string) =>
    e instanceof ApiError && e.status === 403
      ? t("comments.commentPermissionDenied")
      : fallback;

  const submit = async () => {
    const text = body.trim();
    if (!text || posting) return;
    setPosting(true);
    setError("");
    try {
      await apiClient.post(`${SURVEY_API}/surveys/${surveyId}/comments/`, {
        body: text,
        question: questionId,
      });
      setBody("");
      setRefreshKey((key) => key + 1);
    } catch (e) {
      setError(failureMessage(e, t("comments.commentFailed")));
    } finally {
      setPosting(false);
    }
  };

  const submitReply = async (parentId: number) => {
    const text = replyBody.trim();
    if (!text || replying) return;
    setReplying(true);
    setError("");
    try {
      await apiClient.post(`${SURVEY_API}/surveys/${surveyId}/comments/`, {
        body: text,
        question: questionId,
        parent: parentId,
      });
      setReplyBody("");
      setReplyTo(null);
      setRefreshKey((key) => key + 1);
    } catch (e) {
      setError(failureMessage(e, t("comments.commentFailed")));
    } finally {
      setReplying(false);
    }
  };

  const toggleStatus = async (comment: SurveyCommentItem) => {
    const status = comment.status === "resolved" ? "open" : "resolved";
    setBusyId(comment.id);
    setError("");
    try {
      await apiClient.patch(`${SURVEY_API}/comments/${comment.id}/`, { status });
      setRefreshKey((key) => key + 1);
    } catch (e) {
      setError(failureMessage(e, t("comments.actionFailed")));
    } finally {
      setBusyId(null);
    }
  };

  const remove = async (comment: SurveyCommentItem) => {
    if (
      typeof window !== "undefined" &&
      !window.confirm(t("comments.deleteConfirm"))
    )
      return;
    setBusyId(comment.id);
    setError("");
    try {
      await apiClient.delete(`${SURVEY_API}/comments/${comment.id}/`);
      setRefreshKey((key) => key + 1);
    } catch (e) {
      setError(failureMessage(e, t("comments.deleteFailed")));
    } finally {
      setBusyId(null);
    }
  };

  const isOwn = (comment: SurveyCommentItem) =>
    currentUserId !== null && comment.created_by_id === currentUserId;
  const canManage = (comment: SurveyCommentItem) =>
    canWrite || isOwn(comment);

  const meta = (comment: SurveyCommentItem) => (
    <header className={styles.meta}>
      <strong className={styles.author}>{comment.created_by_name}</strong>
      <time
        className={styles.time}
        dateTime={comment.created_at}
        title={absolute(comment.created_at)}
      >
        {relative(comment.created_at)}
      </time>
      <span
        className={
          comment.status === "resolved" ? styles.badgeResolved : styles.badgeOpen
        }
      >
        {comment.status === "resolved"
          ? t("comments.statusResolved")
          : t("comments.statusOpen")}
      </span>
      {typeof comment.revision === "number" && (
        <span className={styles.revision}>
          {t("comments.revision", { revision: comment.revision })}
        </span>
      )}
    </header>
  );

  const actions = (comment: SurveyCommentItem) => {
    if (!canManage(comment)) return null;
    const busy = busyId === comment.id;
    return (
      <div className={styles.actions}>
        <button
          type="button"
          className={styles.action}
          disabled={busy}
          onClick={() => void toggleStatus(comment)}
        >
          {comment.status === "resolved"
            ? t("comments.reopen")
            : t("comments.resolve")}
        </button>
        <button
          type="button"
          className={`${styles.action} ${styles.danger}`}
          disabled={busy}
          onClick={() => void remove(comment)}
        >
          {t("comments.delete")}
        </button>
      </div>
    );
  };

  return (
    <section
      className={styles.comments}
      dir={direction}
      lang={locale}
      aria-label={t("comments.title")}
      title={questionText}
    >
      <h4 className={styles.heading}>{t("comments.title")}</h4>
      {denied && (
        <p className={styles.alert} role="alert">
          {t("comments.permissionDenied")}
        </p>
      )}
      {!denied && loadFailed && (
        <p className={styles.alert} role="alert">
          {t("comments.loadFailed")}
        </p>
      )}
      {!denied && loading && !threads.length && (
        <p className={styles.status} role="status">
          {t("comments.loading")}
        </p>
      )}
      {!denied && !loadFailed && !loading && !threads.length && (
        <p className={styles.empty} role="status">
          {t("comments.empty")}
        </p>
      )}
      {!denied && threads.length > 0 && (
        <div className={styles.threads}>
          {threads.map((thread) => (
            <article key={thread.id} className={styles.thread}>
              {meta(thread)}
              <p className={styles.body}>{thread.body}</p>
              {thread.status === "resolved" && thread.resolved_at && (
                <p className={styles.resolvedNote}>
                  {t("comments.resolvedAt", {
                    time: relative(thread.resolved_at),
                  })}
                </p>
              )}
              {actions(thread)}
              {thread.replies && thread.replies.length > 0 && (
                <div className={styles.replies}>
                  {thread.replies.map((reply) => (
                    <article key={reply.id} className={styles.reply}>
                      {meta(reply)}
                      <p className={styles.body}>{reply.body}</p>
                      {actions(reply)}
                    </article>
                  ))}
                </div>
              )}
              {canComment && (
                replyTo === thread.id ? (
                  <div className={styles.composer}>
                    <textarea
                      className={styles.textarea}
                      rows={2}
                      maxLength={4000}
                      value={replyBody}
                      placeholder={t("comments.replyPlaceholder")}
                      aria-label={t("comments.replyPlaceholder")}
                      onChange={(event) => setReplyBody(event.target.value)}
                    />
                    <div className={styles.composerActions}>
                      <button
                        type="button"
                        className={styles.primary}
                        disabled={replying || !replyBody.trim()}
                        onClick={() => void submitReply(thread.id)}
                      >
                        {replying
                          ? t("comments.posting")
                          : t("comments.replyPost")}
                      </button>
                      <button
                        type="button"
                        className={styles.secondary}
                        onClick={() => {
                          setReplyTo(null);
                          setReplyBody("");
                        }}
                      >
                        {t("comments.cancel")}
                      </button>
                    </div>
                  </div>
                ) : (
                  <button
                    type="button"
                    className={styles.replyButton}
                    onClick={() => {
                      setReplyTo(thread.id);
                      setReplyBody("");
                    }}
                  >
                    {t("comments.reply")}
                  </button>
                )
              )}
            </article>
          ))}
        </div>
      )}
      {!denied && !canComment && (
        <p className={styles.notice} role="status">
          {t("comments.readOnly")}
        </p>
      )}
      {!denied && canComment && (
        <div className={styles.composer}>
          <textarea
            className={styles.textarea}
            rows={3}
            maxLength={4000}
            value={body}
            placeholder={t("comments.placeholder")}
            aria-label={t("comments.placeholder")}
            onChange={(event) => setBody(event.target.value)}
          />
          <div className={styles.composerActions}>
            <button
              type="button"
              className={styles.primary}
              disabled={posting || !body.trim()}
              onClick={() => void submit()}
            >
              {posting ? t("comments.posting") : t("comments.post")}
            </button>
          </div>
        </div>
      )}
      {error && (
        <p className={styles.alert} role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
