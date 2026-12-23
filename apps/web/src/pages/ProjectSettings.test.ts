import { mergeLimits } from "./ProjectSettings";

it("saves the numbers shown and keeps settings the form does not show", () => {
  const stored = { model_privacy: "self_hosted_only", max_tokens: 5, max_model_calls: 9 };
  const form = {
    model_privacy: "self_hosted_only",
    max_tokens: "",
    max_model_calls: "12",
    max_cost_usd_per_month: "50",
  };
  expect(mergeLimits(stored, form)).toEqual({
    model_privacy: "self_hosted_only",
    max_model_calls: 12,
    max_cost_usd_per_month: 50,
  });
});
