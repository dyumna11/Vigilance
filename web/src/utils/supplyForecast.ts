import type { Shelter, SupplyCategoryForecast, SupplyForecast } from "../types";

export const DEFAULT_USAGE_RATES_PER_HOUR: Record<
  "beds" | "fuel_liters" | "food_rations" | "medical_kits",
  number
> = {
  beds: 4,
  fuel_liters: 10,
  food_rations: 8,
  medical_kits: 2,
};

const STOCK_FIELDS: Array<{
  category: "beds" | "fuel_liters" | "food_rations" | "medical_kits";
  stockKey: "beds_free" | "fuel_liters" | "food_rations" | "medical_kits";
}> = [
  { category: "beds", stockKey: "beds_free" },
  { category: "fuel_liters", stockKey: "fuel_liters" },
  { category: "food_rations", stockKey: "food_rations" },
  { category: "medical_kits", stockKey: "medical_kits" },
];

/**
 * Deterministic stock / usage-rate supply runway calculation.
 * Mirrors backend `forecast_supply` in `backend/operations.py`.
 */
export function forecast_supply(
  shelter: Shelter,
  usageRates?: Partial<Record<"beds" | "fuel_liters" | "food_rations" | "medical_kits", number>>,
  warningThresholdHours = 3.0
): SupplyForecast {
  const rates = { ...DEFAULT_USAGE_RATES_PER_HOUR, ...(usageRates ?? {}) };
  const categories: Record<string, SupplyCategoryForecast> = {};

  let minHoursToReserve: number | null = null;
  let limitingCategory: string | null = null;
  let anyBreached = false;
  let anyWarning = false;

  for (const { category, stockKey } of STOCK_FIELDS) {
    const current = Number(shelter[stockKey] ?? 0);
    const reserve = Number(shelter.minimum_reserve?.[category] ?? 0);
    const rate = Number(rates[category] ?? DEFAULT_USAGE_RATES_PER_HOUR[category]);
    if (rate <= 0) {
      throw new Error(`Usage rate for '${category}' must be positive, got ${rate}.`);
    }

    const aboveReserve = current - reserve;
    const hoursToReserve = Math.round((Math.max(0, aboveReserve) / rate) * 100) / 100;
    const hoursToDepletion = Math.round((Math.max(0, current) / rate) * 100) / 100;

    let status: "ok" | "warning" | "breached";
    if (aboveReserve <= 0) {
      status = "breached";
      anyBreached = true;
    } else if (hoursToReserve <= warningThresholdHours) {
      status = "warning";
      anyWarning = true;
    } else {
      status = "ok";
    }

    categories[category] = {
      current,
      minimum_reserve: reserve,
      above_reserve: aboveReserve,
      usage_rate_per_hour: rate,
      hours_to_reserve: hoursToReserve,
      hours_to_depletion: hoursToDepletion,
      status,
    };

    if (minHoursToReserve === null || hoursToReserve < minHoursToReserve) {
      minHoursToReserve = hoursToReserve;
      limitingCategory = category;
    }
  }

  const effectiveMinHours = minHoursToReserve ?? 0;
  const shelterStatus = shelter.status || "operational";

  let alertLevel: "ok" | "warning" | "critical";
  if (anyBreached || (shelterStatus === "low_supply_warning" && effectiveMinHours <= 2.0)) {
    alertLevel = "critical";
  } else if (anyWarning || shelterStatus === "low_supply_warning") {
    alertLevel = "warning";
  } else {
    alertLevel = "ok";
  }

  return {
    shelter_id: shelter.id,
    shelter_name: shelter.name,
    village_id: shelter.village_id,
    village: shelter.village,
    shelter_status: shelterStatus,
    alert_level: alertLevel,
    needs_resupply: alertLevel === "warning" || alertLevel === "critical",
    min_hours_to_reserve: effectiveMinHours,
    limiting_category: limitingCategory,
    categories,
    is_simulation: true,
  };
}
