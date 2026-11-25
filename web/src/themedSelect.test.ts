import { computeMenuPosition } from "./themedSelect.ts";

function assert(condition: boolean, message: string): void {
  if (!condition) {
    throw new Error(message);
  }
}

// 1. 下方空间充足时向下展开
{
  const position = computeMenuPosition(
    { left: 100, top: 100, right: 300, bottom: 130, width: 200 },
    220,
    1000,
    800,
  );
  assert(position.left === 100, "left 应贴合触发器");
  assert(position.top === 134, "top 应在触发器下方 4px");
  assert(position.width === 200, "菜单宽度应跟随触发器");
  assert(position.maxHeight === 220, "下方空间足够时不应压缩高度");
}

// 2. 底部空间不足时向上翻转
{
  const position = computeMenuPosition(
    { left: 100, top: 700, right: 300, bottom: 730, width: 200 },
    220,
    1000,
    800,
  );
  assert(position.top === 476, "应翻转到触发器上方");
  assert(position.maxHeight === 220, "上方空间足够时保留完整高度");
}

// 3. 右侧越界时贴住视口右边
{
  const position = computeMenuPosition(
    { left: 900, top: 100, right: 1100, bottom: 130, width: 200 },
    220,
    1000,
    800,
  );
  assert(position.left === 792, "菜单应夹在视口内");
  assert(position.width === 200, "宽度不应超过触发器宽度");
}

// 4. 窄触发器至少使用 200px 菜单宽度
{
  const position = computeMenuPosition(
    { left: 10, top: 100, right: 50, bottom: 130, width: 40 },
    100,
    1000,
    800,
  );
  assert(position.width === 200, "窄触发器应展开到最小菜单宽度");
  assert(position.left === 10, "左侧空间充足时应保持左对齐");
}

console.log("themedSelect: 4 checks passed");
