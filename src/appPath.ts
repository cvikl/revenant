export function appPath(path: string) {
  return import.meta.env.BASE_URL + path.replace(/^\//, "");
}
