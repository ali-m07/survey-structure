import Link from "next/link";
import { useTranslation } from "react-i18next";

export default function InsightsNav({ current }: { current: "analytics" | "ai-insights" }) {
  const { t } = useTranslation("app");
  const links = [
    ["workspace", "nav.workspace"],
    ["surveys", "nav.surveys"],
    ["analytics", "nav.analytics"],
    ["ai-insights", "ai.title"],
  ];
  return (
    <nav aria-label={t("analytics.title")} className="mb-6 flex flex-wrap items-center gap-2 rounded-2xl border border-[#e3dce5] bg-white p-3">
      {links.map(([path, key]) => (
        <Link key={path} href={"/" + path} aria-current={current === path ? "page" : undefined}
          className="inline-flex min-h-11 items-center rounded-xl px-3 text-sm font-semibold text-[#52345c] hover:bg-[#f3ebf6] aria-[current=page]:bg-[#482c50] aria-[current=page]:text-white">
          {t(key)}
        </Link>
      ))}
    </nav>
  );
}
