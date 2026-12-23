// Envoie par ntfy la notification chiffrée laissée par Cloudflare (cloudflare/src/github.js, relayer).
//   node .github/relais.mjs FICHIER      Secrets : NTFY_TOKEN, NTFY_TOPIC. N'affiche jamais le texte.
import { createDecipheriv, createHash } from "node:crypto";
import fs from "node:fs";
import { fileURLToPath } from "node:url";

export function dechiffrer(colis, jeton) {
  const o = Buffer.from(colis, "base64"), cle = createHash("sha256").update(`relais ${jeton}`).digest();
  const d = createDecipheriv("aes-256-gcm", cle, o.subarray(0, 12));
  d.setAuthTag(o.subarray(-16));
  return JSON.parse(Buffer.concat([d.update(o.subarray(12, -16)), d.final()]).toString());
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { texte, priorite } = dechiffrer(fs.readFileSync(process.argv[2], "utf8"), process.env.NTFY_TOKEN);
  for (let essai = 1; ; essai++) {
    const r = await fetch(`https://ntfy.sh/${process.env.NTFY_TOPIC}`, {
      method: "POST", body: texte, headers: { Authorization: `Bearer ${process.env.NTFY_TOKEN}`, Title: "Argent - Prix crypto", Priority: priorite },
    }).catch(() => ({ ok: false, status: "aucune réponse" }));
    console.log(`Essai ${essai} : ntfy répond ${r.status}`);
    if (r.ok) break;
    if (essai === 6) process.exit(1);
    await new Promise((f) => setTimeout(f, 15000));
  }
}
