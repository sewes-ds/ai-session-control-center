const { test } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const app = fs.readFileSync(path.join(__dirname, "../frontend/telegram-miniapp/assets/app.js"), "utf8");
const first = app.indexOf("  function awaitingDelivery(");
const last = app.indexOf("  function projectCard(", first);
assert.ok(first >= 0 && last > first);
const ui = vm.createContext({ statusPill: (label, tone) => ({ label, tone }), formatElapsedSince: () => "" });
vm.runInContext(app.slice(first, last), ui);

for (const [delivery, reason] of [["PENDING", "DEFERRED"], ["PENDING", "QUEUED"],
  ["UNKNOWN", "UNKNOWN"], ["UNKNOWN", "FOLLOWUP_OVERDUE"]]) {
  test("delivery status takes priority over readiness: " + reason, () => {
    const health = { health: "RUNTIME_HEALTHY", channel_delivery: delivery,
      channel_delivery_reason: reason, channel_delivery_age_seconds: 65 };
    const project = { activity_status: "ready", runtime_binding_health: health };
    assert.equal(ui.activityPill(project), "");
    assert.equal(ui.runtimeHealthPill(project), "");
    assert.match(ui.deliveryPill(project).label, /65 с/);
    if (delivery === "UNKNOWN") assert.match(ui.deliveryPill(project).label, /Не отправляйте повторно/);
    if (reason === "DEFERRED") assert.match(ui.deliveryPill(project).label, /В очереди/);
    health.health = "ERROR";
    assert.equal(ui.runtimeHealthPill(project).tone, "danger");
    health.health = "RUNTIME_HEALTHY";
    health.channel_delivery = null;
    assert.equal(ui.deliveryPill(project), "");
    assert.equal(ui.runtimeHealthPill(project).tone, "success");
    assert.equal(ui.activityPill(project).tone, "success");
  });
}
