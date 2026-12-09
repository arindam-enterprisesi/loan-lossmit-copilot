// What each form asks. The names are the ones the backend reads (services/portal.py and pl_inputs.py).
import type { Kind } from "@/lib/lending";

export interface Question {
  name: string;
  label: string;
  type: "text" | "date" | "number" | "money" | "yesno" | "choice" | "long";
  options?: [string, string][];
  optional?: boolean;
}

const YOU: Question[] = [
  { name: "full_name", label: "Full name", type: "text" },
  { name: "date_of_birth", label: "Date of birth", type: "date" },
  { name: "address", label: "Home address", type: "text" },
];

export const QUESTIONS: Record<Kind, Question[]> = {
  personal_loan: [
    ...YOU,
    { name: "national_id_number", label: "National ID number", type: "text" },
    { name: "resident", label: "Do you live in Barbados?", type: "yesno" },
    { name: "employer_name", label: "Employer", type: "text" },
    {
      name: "employment_type",
      label: "Type of job",
      type: "choice",
      options: [
        ["permanent", "Permanent"],
        ["temporary", "Temporary or contract"],
        ["probation", "On probation"],
        ["self_employed", "Self-employed"],
        ["retired", "Retired"],
      ],
    },
    { name: "employment_start_date", label: "Date you started this job", type: "date" },
    { name: "household_size", label: "People in your household, including you", type: "number" },
    { name: "monthly_gross_income", label: "Monthly pay before deductions (BBD)", type: "money" },
    { name: "monthly_net_income", label: "Monthly take-home pay (BBD)", type: "money" },
    { name: "monthly_other_income", label: "Other monthly income (BBD)", type: "money", optional: true },
    { name: "housing_cost", label: "Monthly rent or housing cost (BBD)", type: "money" },
    { name: "living_costs", label: "Other monthly living costs (BBD)", type: "money", optional: true },
    { name: "politically_exposed", label: "Do you, or a close relative, hold a senior public office?", type: "yesno" },
  ],
  mortgage: [
    ...YOU,
    { name: "employer_name", label: "Employer", type: "text" },
    { name: "employment_start_date", label: "Date you started this job", type: "date" },
    { name: "monthly_gross_income", label: "Monthly pay before deductions (USD)", type: "money" },
    { name: "property_address", label: "Address of the property", type: "text", optional: true },
    { name: "property_value", label: "Property value or price (USD)", type: "money" },
  ],
  hardship: [
    { name: "full_name", label: "Full name", type: "text" },
    { name: "loan_number", label: "Loan number", type: "text" },
    { name: "date_of_birth", label: "Date of birth", type: "date" },
    { name: "postal_code", label: "ZIP code of the property", type: "text" },
    { name: "what_happened", label: "What happened?", type: "long" },
    { name: "monthly_income", label: "Monthly household income now (USD)", type: "money" },
    { name: "monthly_expenses", label: "Monthly household expenses (USD)", type: "money" },
  ],
};

export const DEBT_KINDS: [string, string][] = [
  ["credit_card", "Credit card"],
  ["personal_loan", "Personal loan"],
  ["vehicle_loan", "Vehicle loan"],
  ["mortgage", "Mortgage"],
  ["buy_now_pay_later", "Buy now, pay later"],
  ["guarantee", "Loan I guarantee for someone"],
];

export const PURPOSES: Record<Exclude<Kind, "hardship">, [string, string][]> = {
  personal_loan: [
    ["home_improvement", "Home improvement"],
    ["vehicle", "Vehicle"],
    ["education", "Education"],
    ["medical", "Medical"],
    ["debt_consolidation", "Paying off other debts"],
    ["other", "Something else"],
  ],
  mortgage: [
    ["purchase", "Buying a home"],
    ["refinance", "Refinancing"],
  ],
};
