export const likertPresets = [
  { id: "agreement3", label: "presetAgreement3", keys: ["disagree", "neutral", "agree"] },
  { id: "agreement5", label: "presetAgreement5", keys: ["stronglyDisagree", "disagree", "neitherAgreeNorDisagree", "agree", "stronglyAgree"] },
  { id: "agreement7", label: "presetAgreement7", keys: ["stronglyDisagree", "disagree", "somewhatDisagree", "neitherAgreeNorDisagree", "somewhatAgree", "agree", "stronglyAgree"] },
  { id: "satisfaction5", label: "presetSatisfaction5", keys: ["satisfactionVeryDissatisfied", "satisfactionDissatisfied", "satisfactionNeutral", "satisfactionSatisfied", "satisfactionVerySatisfied"] },
] as const;

export const agreementKeys = likertPresets[1].keys;
