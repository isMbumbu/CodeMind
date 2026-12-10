import { useState } from "react";
import { registerFarmer } from "../api/farmers";

export function RegisterForm() {
  const [name, setName] = useState("");
  const [phone, setPhone] = useState("");

  async function onSubmit() {
    await registerFarmer({ name, phone, cooperative_id: 1 });
  }

  return (
    <form onSubmit={onSubmit}>
      <input value={name} onChange={(e) => setName(e.target.value)} />
      <input value={phone} onChange={(e) => setPhone(e.target.value)} />
      <button type="submit">Register</button>
    </form>
  );
}
