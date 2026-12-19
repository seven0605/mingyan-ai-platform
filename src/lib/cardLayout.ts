import type { AssetItem } from "../types";
import { isCollectiveCharacter } from "./assetStandards";

export const wrongPortrait = /无分栏|无拼贴|仅一张全身照|单人全身定妆照|不要四宫格|禁止四宫格|不得输出四宫格/;

export function legacyLayout(item: AssetItem) {
  const main = item.referenceImages.find(v => v.id === item.primaryReferenceImageId);
  if (!main || item.kind !== "character" || main.role !== "asset-card") return false;
  return isCollectiveCharacter(item.kind, item.name, item.visualAnchor)
    ? main.aspectRatio !== "16:9"
    : main.aspectRatio !== "9:16" || wrongPortrait.test(main.prompt);
}

// Only estimate a horizontal boundary with support on both halves. Avoid
// treating a collar, a face edge or one prominent fold as a panel divider.
export function rowBoundary({width, height, data}: ImageData) {
  let peak = 0, row = 0;
  const scores: number[] = [];
  for (let y = Math.floor(height * .30); y < height * .60; y++) {
    const halves = [0, 0];
    for (let x = 0; x < width; x++) {
      const i = (width * y + x) * 4, j = i - width * 4;
      const delta = Math.max(Math.abs(data[i] - data[j]), Math.abs(data[i+1] - data[j+1]), Math.abs(data[i+2] - data[j+2]));
      halves[Number(x >= width/2)] += Math.min(40, Math.max(0, delta - 3));
    }
    const score = Math.min(...halves) * 2 / width;
    scores.push(score);
    if (score > peak) { peak = score; row = y; }
  }
  const typical = scores.sort((a,b) => a-b)[Math.floor(scores.length*.95)];
  return peak >= 5 && peak > typical * 2 ? Math.round(row * 1000 / height) / 10 : null;
}

export function inspectCard(image: HTMLImageElement) {
  if (Math.abs(image.naturalWidth / image.naturalHeight - 9/16) > .005) {
    return { warn:true, text:"画幅不符，应为 9:16 竖版。" };
  }
  try {
    const canvas = document.createElement("canvas");
    canvas.height = Math.min(1600, image.naturalHeight);
    canvas.width = Math.round(canvas.height * image.naturalWidth / image.naturalHeight);
    const ctx = canvas.getContext("2d", {willReadFrequently:true});
    if (ctx) {
      ctx.drawImage(image,0,0,canvas.width,canvas.height);
      const split = rowBoundary(ctx.getImageData(0,0,canvas.width,canvas.height));
      if (split !== null) {
        const warn = Math.abs(split - 45) > .2;
        return { warn, text:`估计横线在 ${split}%${warn ? "，偏离 45% 目标" : "，接近 45%"}。请放大核对侧脸、衣背和鞋。` };
      }
    }
  } catch { /* Do not upload or block the original on a read failure. */ }
  return { warn:true, text:"未识别到清晰横线，请放大检查四宫格。" };
}
