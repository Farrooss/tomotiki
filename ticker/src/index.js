// Starts tomotiki's workflows on time, because GitHub's own `schedule` trigger skips most hours.
// Runs at minute 7 of every hour (wrangler.jsonc). A dispatched run always updates (it skips the
// `due` check), so the hours here must match update_every_hours in the configs:
//   update.yml   (tech)                       config/site.yml               2 h
//   sections.yml (manutd, handhelds, startrek) sections/*/config/site.yml   2 h
//   jobs.yml     (jobs)                       jobs/config/site.yml          3 h
// GitHub's own crons stay in the workflows as a backup; their `due` check skips them when a
// dispatched run has just updated.

const REPO = "Farrooss/tomotiki";
const WORKFLOWS = [
  { file: "update.yml", everyHours: 2 },
  { file: "sections.yml", everyHours: 2 },
  { file: "jobs.yml", everyHours: 3 },
];

export function dueWorkflows(date) {
  const hour = date.getUTCHours();
  return WORKFLOWS.filter((w) => hour % w.everyHours === 0).map((w) => w.file);
}

async function dispatch(env, file) {
  const res = await fetch(
    `https://api.github.com/repos/${REPO}/actions/workflows/${file}/dispatches`,
    {
      method: "POST",
      headers: {
        Authorization: `Bearer ${env.GITHUB_DISPATCH_TOKEN}`,
        Accept: "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "tomotiki-ticker",
        "Content-Type": "application/json",
      },
      body: JSON.stringify({ ref: "main" }),
    },
  );
  if (res.status === 204) {
    console.log(`started ${file}`);
  } else {
    console.error(`could not start ${file}: ${res.status} ${await res.text()}`);
  }
}

export default {
  async scheduled(event, env, ctx) {
    if (!env.GITHUB_DISPATCH_TOKEN) {
      console.error("No GITHUB_DISPATCH_TOKEN secret: nothing started.");
      return;
    }
    for (const file of dueWorkflows(new Date(event.scheduledTime))) {
      ctx.waitUntil(dispatch(env, file));
    }
  },
};
