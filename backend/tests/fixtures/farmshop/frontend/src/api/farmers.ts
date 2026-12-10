export interface FarmerInput {
  name: string;
  phone: string;
  cooperative_id: number;
}

export async function registerFarmer(input: FarmerInput) {
  const response = await fetch("/api/farmers", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return response.json();
}

export const getFarmer = (id: number) => fetch(`/api/farmers/${id}`).then((r) => r.json());

export async function cancelFarmer(id: number) {
  // No backend route handles this: the trace should report the missing link.
  return fetch(`/api/farmers/${id}`, { method: "DELETE" });
}
