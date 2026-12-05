import { useTranslation } from "react-i18next"

/** Translated "Close" label used by dialog/sheet close buttons (i18n patch of shadcn/ui). */
export function CloseLabel() {
  const { t } = useTranslation()
  return <>{t("common.close")}</>
}
