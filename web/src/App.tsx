import { lazy, Suspense } from "react";
import { Route, Routes } from "react-router-dom";
import { useTranslation } from "react-i18next";

// Split the TV receiver (/ecran) from the console shell so neither downloads the other's code.
const Screen = lazy(() => import("./pages/Screen"));
const ConsoleApp = lazy(() => import("./ConsoleApp"));

export default function App() {
  const { t } = useTranslation();
  return (
    <Routes>
      <Route
        path="/ecran"
        element={
          <Suspense fallback={<div className="fixed inset-0 bg-black" />}>
            <Screen />
          </Suspense>
        }
      />
      <Route
        path="/*"
        element={
          <Suspense fallback={<p className="px-4 py-16 text-center text-muted">{t("common.loading")}</p>}>
            <ConsoleApp />
          </Suspense>
        }
      />
    </Routes>
  );
}
