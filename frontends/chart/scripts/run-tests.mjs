import { spawnSync } from "node:child_process";
import { readdirSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";

const srcDir = join(dirname(fileURLToPath(import.meta.url)), "..", "src");
const files = readdirSync(srcDir)
  .filter((name) => name.endsWith(".test.ts"))
  .sort();

let failed = 0;
for (const name of files) {
  const result = spawnSync(process.execPath, [join(srcDir, name)], {
    stdio: "inherit",
  });
  if (result.status !== 0) {
    failed += 1;
    console.error(`失败：${name}`);
  }
}
if (failed > 0) {
  console.error(`${failed}/${files.length} 个前端测试文件失败`);
  process.exit(1);
}
console.log(`全部 ${files.length} 个前端测试文件通过`);
