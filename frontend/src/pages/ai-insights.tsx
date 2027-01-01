import InsightsNav from "../components/InsightsNav";
import { useTranslation } from "react-i18next";
import { useLocale } from "../i18n/LocaleProvider";
import React, { useState } from "react";
import { useRouter } from "next/router";
import Head from "next/head";

export default function AIInsights() {
  const { t } = useTranslation("app");
  const { locale, direction } = useLocale();
  const router = useRouter();
  const [prompt, setPrompt] = useState("");
  const [response, setResponse] = useState("");
  const [loading, setLoading] = useState(false);

  const handleChat = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!prompt.trim()) return;

    setLoading(true);
    setResponse("");

    try {
      const response = await fetch(
        `http://localhost:8004/api/v1/models/chat?prompt=${encodeURIComponent(prompt)}&model=gemma3`,
      );

      if (response.ok) {
        const data = await response.json();
        setResponse(data.response || data.message || t("ai.noResponse"));
      } else {
        setResponse(t("ai.unavailable"));
      }
    } catch (error) {
      console.error("Error:", error);
      setResponse(t("ai.unavailable"));
    } finally {
      setLoading(false);
    }
  };

  const handleSentimentAnalysis = async () => {
    setLoading(true);
    setResponse("");

    const sampleText = prompt || t("ai.sample");

    try {
      const response = await fetch(
        "http://localhost:8004/api/v1/sentiment/analyze",
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
          },
          body: JSON.stringify({
            text: sampleText,
            language: locale,
          }),
        },
      );

      if (response.ok) {
        const data = await response.json();
        setResponse(
          t("ai.result", {
            sentiment: data.sentiment,
            score: data.score,
            emotions: JSON.stringify(data.emotions, null, 2),
          }),
        );
      } else {
        setResponse(t("ai.unavailable"));
      }
    } catch (error) {
      console.error("Error:", error);
      setResponse(t("ai.unavailable"));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      dir={direction}
      lang={locale}
      className="min-h-screen bg-[#f7f5f2] text-[#34223a]"
    >
      <Head>
        <title>{t("ai.title")}</title>
        <meta name="description" content={t("ai.description")} />
      </Head>

      <main className="mx-auto max-w-5xl px-4 py-4 md:p-8">
        <InsightsNav current="ai-insights" />
        <div className="mb-8">
          <h1 className="text-3xl font-bold text-[#34223a] mb-2">
            {t("ai.title")}
          </h1>
          <p className="text-gray-600">{t("ai.description")}</p>
        </div>

        <div className="grid grid-cols-1 lg:grid-cols-2 gap-8">
          {/* Chat Interface */}
          <div className="bg-white rounded-2xl border border-[#e3dce5] p-5">
            <h2 className="text-2xl font-semibold text-gray-800 mb-4">
              {t("ai.chatTitle")}
            </h2>
            <form onSubmit={handleChat} className="mb-4">
              <textarea
                value={prompt}
                onChange={(e) => setPrompt(e.target.value)}
                placeholder={t("ai.prompt")}
                className="w-full px-4 py-2 border border-gray-300 rounded-lg focus:ring-2 focus:ring-[#704478] focus:border-transparent mb-4"
                rows={4}
              />
              <div className="flex gap-4">
                <button
                  type="submit"
                  disabled={loading}
                  className="flex-1 bg-[#482c50] text-white px-4 py-2 rounded-lg hover:bg-[#704478] transition-colors disabled:opacity-50"
                >
                  {loading ? t("ai.processing") : t("ai.send")}
                </button>
                <button
                  type="button"
                  onClick={handleSentimentAnalysis}
                  disabled={loading}
                  className="flex-1 bg-[#f3ebf6] text-[#482c50] px-4 py-2 rounded-lg hover:bg-[#e8d9ee] transition-colors disabled:opacity-50"
                >
                  {t("ai.analyze")}
                </button>
              </div>
            </form>
          </div>

          {/* Response Area */}
          <div className="bg-white rounded-2xl border border-[#e3dce5] p-5">
            <h2 className="text-2xl font-semibold text-gray-800 mb-4">
              {t("ai.response")}
            </h2>
            <div className="bg-gray-50 rounded-lg p-4 min-h-[200px]">
              {loading ? (
                <div className="flex items-center justify-center h-full">
                  <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-[#482c50]"></div>
                </div>
              ) : response ? (
                <pre className="whitespace-pre-wrap text-gray-800">
                  {response}
                </pre>
              ) : (
                <p className="text-gray-500">{t("ai.empty")}</p>
              )}
            </div>
          </div>
        </div>

        {/* AI Features */}
        <div className="mt-8 bg-white rounded-lg shadow-md p-8">
          <h2 className="text-2xl font-semibold text-gray-800 mb-4">
            {t("ai.features")}
          </h2>
          <div className="grid grid-cols-1 md:grid-cols-3 gap-6">
            <div className="bg-[#f5f1f7] rounded-lg p-6">
              <h3 className="text-lg font-semibold text-gray-800 mb-2">
                {t("ai.chat")}
              </h3>
              <p className="text-gray-600">{t("ai.chatDetail")}</p>
            </div>
            <div className="bg-green-50 rounded-lg p-6">
              <h3 className="text-lg font-semibold text-gray-800 mb-2">
                {t("ai.sentiment")}
              </h3>
              <p className="text-gray-600">{t("ai.sentimentDetail")}</p>
            </div>
            <div className="bg-[#f5f1f7] rounded-lg p-6">
              <h3 className="text-lg font-semibold text-gray-800 mb-2">
                {t("ai.predictive")}
              </h3>
              <p className="text-gray-600">{t("ai.predictiveDetail")}</p>
            </div>
          </div>
        </div>

        {/* Service Status */}
        <div className="mt-8 p-4 bg-yellow-50 border border-yellow-200 rounded-lg">
          <p className="text-sm text-yellow-800">{t("ai.note")}</p>
        </div>
      </main>
    </div>
  );
}
