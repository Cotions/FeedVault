import { configureProfileEffects, createHttpEffectsApi } from "vlt-ui/effects";

configureProfileEffects({
  storageKey: "fv:profile-effects",
  eventName: "fv:profile-effects",
  api: createHttpEffectsApi({
    baseUrl: "/api/profile-effects",
    headers: { "X-FeedVlt": "1" },
  }),
});

export * from "vlt-ui/effects";
