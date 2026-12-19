import type { Project } from "../types";

// Keep the same marker on the picker, checkpoint and destination even after sorting or filtering.
export function projectCode(project: Project) {
  return "#" + project.id.slice(0, 8);
}

export function projectMatches(project: Project, query: string) {
  return project.name.toLocaleLowerCase().includes(query)
    || project.id.toLowerCase().startsWith(query.replace(/^#/, ""));
}
