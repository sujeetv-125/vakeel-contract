import { useCallback, useEffect, useState } from "react";

export type AppRoute =
  | { page: "landing" }
  | { page: "dashboard" }
  | { page: "workspace"; contractId: string };

export function parseHashRoute(hash: string): AppRoute {
  const cleaned = hash.replace(/^#/, "").trim();
  if (!cleaned || cleaned === "/") {
    return { page: "landing" };
  }
  if (cleaned === "/dashboard") {
    return { page: "dashboard" };
  }
  const match = cleaned.match(/^\/contracts\/([A-Za-z0-9_-]+)$/);
  if (match) {
    return { page: "workspace", contractId: decodeURIComponent(match[1]) };
  }
  return { page: "landing" };
}

export function routeToHash(route: AppRoute): string {
  switch (route.page) {
    case "landing":
      return "#/";
    case "dashboard":
      return "#/dashboard";
    case "workspace":
      return `#/contracts/${encodeURIComponent(route.contractId)}`;
  }
}

export function useHashRoute() {
  const [route, setRoute] = useState<AppRoute>(() =>
    parseHashRoute(window.location.hash),
  );

  useEffect(() => {
    const onHashChange = () => {
      setRoute(parseHashRoute(window.location.hash));
    };
    window.addEventListener("hashchange", onHashChange);
    return () => window.removeEventListener("hashchange", onHashChange);
  }, []);

  const navigate = useCallback((next: AppRoute) => {
    const targetHash = routeToHash(next);
    if (window.location.hash !== targetHash) {
      window.location.hash = targetHash;
    }
    setRoute(next);
  }, []);

  return { route, navigate };
}