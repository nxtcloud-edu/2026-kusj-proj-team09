import assert from "node:assert/strict";
import { createServer } from "node:http";
import { readFile, mkdtemp, rm } from "node:fs/promises";
import { execFileSync } from "node:child_process";
import { tmpdir } from "node:os";
import { dirname, resolve, extname, sep } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright-core";
import { PDFDocument, PDFName } from "pdf-lib";

const here = dirname(fileURLToPath(import.meta.url));
const root = resolve(here, "../..");
const frontend = resolve(root, "frontend");
const dataset = resolve(root, "tests/dataset/files");
const libs = {
  "/vendor/pdf.min.js": "pdfjs-dist/build/pdf.min.js",
  "/vendor/pdf.worker.min.js": "pdfjs-dist/build/pdf.worker.min.js",
  "/vendor/pdf-lib.min.js": "pdf-lib/dist/pdf-lib.min.js",
};
let objectBytes;
const server = createServer(async (req, res) => {
  try {
    const path = new URL(req.url, "http://localhost").pathname;
    if (path === "/slides") {
      res.writeHead(200,{"Content-Type":"text/html; charset=utf-8"});
      return res.end(await readFile(resolve(root,"docs/qa/presentation.html")));
    }
    if (path === "/object" && objectBytes) {
      res.writeHead(200,{"Content-Type":"image/jpeg","Content-Disposition":"attachment; filename=masked_ab12cd34.jpg"});
      return res.end(objectBytes);
    }
    const file = resolve(frontend, "." + (path === "/" ? "/index.html" : path));
    assert.ok(file.startsWith(frontend + sep));
    let body = await readFile(libs[path] ? resolve(here, "node_modules", libs[path]) : file);
    if (path === "/config.js") body = "window.APP_CONFIG={API_BASE_URL:'/api/v1'}";
    if (path === "/" || path === "/js/mask-controller.js") {
      body = body.toString().replaceAll("https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/", "/vendor/")
        .replaceAll("https://unpkg.com/pdf-lib@1.17.1/dist/", "/vendor/");
    }
    res.setHeader("Content-Type", { ".png":"image/png", ".js": "text/javascript", ".css": "text/css", ".html": "text/html; charset=utf-8" }[extname(file)] || "application/octet-stream");
    res.end(body);
  } catch { res.writeHead(404).end(); }
});
await new Promise(done => server.listen(0, "127.0.0.1", done));
const origin = "http://127.0.0.1:" + server.address().port;
const box = (x,y,w,h) => [[x,y],[x+w,y],[x+w,y+h],[x,y+h]];
const id = "ab12cd34-0000-4000-8000-000000000001";
const expiry = new Date(Date.now() + 86400000).toISOString();
const types = [
  {code:"PHONE",label:"전화번호",default_selected:true},
  {code:"RRN",label:"주민등록번호",default_selected:true}
];

async function download(page) {
  const event = page.waitForEvent("download");
  await page.click("#btn-download-masked");
  const result = await event;
  return { name: result.suggestedFilename(), data: await readFile(await result.path()) };
}
async function imagePixels(page, bytes) {
  return page.evaluate(async bytes => {
    const bitmap = await createImageBitmap(new Blob([Uint8Array.from(bytes)]));
    const canvas = document.createElement("canvas");
    canvas.width = bitmap.width;
    canvas.height = bitmap.height;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(bitmap,0,0);
    const channel = (x,y) => ctx.getImageData(x,y,1,1).data[0];
    return [bitmap.width,bitmap.height,channel(70,80),channel(300,400),channel(400,400)];
  }, Array.from(bytes));
}
async function waybillScenario(browser, viewport) {
  const context = await browser.newContext({viewport, hasTouch:viewport.width < 768});
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  let posts = 0, failImage = false, failJob = false, releaseTypes;
  const gate = new Promise(resolve => releaseTypes = resolve);
  const faults = [];
  page.on("pageerror", error => faults.push(error.message));
  await context.route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    if (url.origin !== origin) {
      faults.push("unexpected external request");
      return route.abort();
    }
    if (failImage && url.pathname === "/waybill.png") return route.fulfill({status:404});
    if (!url.pathname.startsWith("/api/")) return route.continue();
    if (url.pathname.endsWith("/mask-types")) {
      await gate;
      return route.fulfill({json:{mask_types:[...types, {code:"CODE",label:"QR / 바코드",default_selected:true}]}});
    }
    if (!url.pathname.endsWith("/jobs") || req.method() !== "POST") {
      faults.push("unexpected request: " + url.pathname);
      return route.abort();
    }
    posts++;
    const form = await new Response(req.postDataBuffer(), {headers:{"content-type":req.headers()["content-type"]}}).formData();
    const file = form.get("file");
    assert.equal(file.name, "upload");
    assert.equal(file.type, "image/png");
    if (failJob) return route.fulfill({status:503,json:{error:{code:"WORKER_ERROR"}}});
    return route.fulfill({json:{job_id:id,file_type:"IMAGE",page_count:1,
      pages:[{page:1,width:900,height:600,preset:"SHIPPING"}],detections:[
        {id:"d",type:"PHONE",page:1,score:0.79,polygon:box(139,160,160,30)},
        {id:"qr",type:"CODE",kind:"QR",page:1,polygon:box(20,20,500,450)},
        {id:"bar",type:"CODE",kind:"BARCODE",page:1,polygon:box(530,350,300,60)}
      ],text_boxes:[],summary:{detected_count:3}}});
  });
  try {
    await page.goto(origin+"/about.html");
    await page.locator("main [data-try-waybill]").evaluate(button => {button.click(); button.click();});
    await page.waitForSelector("#btn-accept-disclaimer");
    assert.equal(posts,0);
    await page.check("#chk-disclaimer");
    await page.click("#btn-accept-disclaimer");
    assert.equal(posts,0);
    releaseTypes();
    await page.waitForSelector("#result-type-list input");
    assert.equal(posts,1);
    assert.equal(await page.evaluate(()=>sessionStorage.length),0);
    const qr = page.locator('[data-focus-key="type-QR"]');
    const bar = page.locator('[data-focus-key="type-BARCODE"]');
    const phone = page.locator('[data-focus-key="type-PHONE"]');
    assert.equal(await page.inputValue("#document-preset"), "SHIPPING");
    assert.match(await page.textContent("#review-warning"), /확인 필요 1건/);
    await qr.uncheck();
    await page.click("#apply-preset");
    await page.waitForSelector('[data-focus-key="type-QR"]:checked');
    await page.click("#btn-undo");
    await page.waitForSelector('[data-focus-key="type-QR"]:not(:checked)');
    assert.equal(posts,1);
    assert.ok(await bar.isChecked());
    const canvas = page.locator("#preview-canvas");
    await canvas.scrollIntoViewIfNeeded();
    const bounds = await canvas.boundingBox();
    const point = {x:bounds.width*210/900,y:bounds.height*175/600};
    await canvas.click({position:point});
    assert.ok(!(await phone.isChecked()));
    assert.ok(!(await qr.isChecked()));
    await canvas.click({position:point});
    assert.ok(await qr.isChecked());
    assert.ok(!(await phone.isChecked()));
    await phone.check();
    assert.deepEqual((await imagePixels(page,(await download(page)).data)).slice(0,2),[900,600]);
    await page.click("#btn-new-file");
    await page.reload();
    await page.waitForSelector("#btn-select-file:enabled");
    assert.equal(posts,1);
    await page.goBack();
    await page.waitForSelector("footer [data-try-waybill]:enabled");
    await page.click("footer [data-try-waybill]");
    await page.waitForSelector("#result-type-list input");
    assert.equal(posts,2);
    await page.click("#btn-new-file");
    await page.click("#about-link");
    failImage = true;
    await page.click("main [data-try-waybill]");
    await page.waitForSelector("#btn-retry-waybill:visible");
    assert.equal(posts,2);
    assert.ok(await page.locator("#btn-select-file").isEnabled());
    failImage = false;
    failJob = true;
    await page.click("#btn-retry-waybill");
    await page.waitForSelector('#error-banner[data-code="WORKER_ERROR"]');
    assert.equal(posts,3);
    failJob = false;
    await page.click("#btn-start-detect");
    await page.waitForSelector("#result-type-list input");
    assert.equal(posts,4);
    await page.click("#btn-new-file");
    await page.goto(origin+"/#waybill");
    await page.waitForSelector("#btn-select-file:enabled");
    assert.equal(posts,4);
    assert.deepEqual(faults,[]);
    console.log("PASS",viewport.width,"waybill consent, auto-start, one-time navigation, retry, download");
  } finally {
    releaseTypes();
    await context.close();
  }
}

async function scenario(browser, viewport) {
  const mobile = viewport.width < 768;
  const context = await browser.newContext({viewport, hasTouch:mobile, serviceWorkers:"block"});
  const page = await context.newPage();
  page.setDefaultTimeout(8000);
  const capture = async name => {
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth), name);
    if (mobile) {
      await page.setViewportSize({width:320,height:640});
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth), name + " at 320px");
      await page.setViewportSize(viewport);
    }
    if (process.env.QA_SCREENSHOTS) await page.screenshot({
      path: resolve(process.env.QA_SCREENSHOTS, viewport.width + "-" + name + ".png"), fullPage: true
    });
  };
  const faults = [];
  let maskTypesRequest;
  page.on("pageerror", () => faults.push("pageerror"));
  let rrn = false, pdf = false, large = false, posts = 0, saved = false, deleted = false, savedBytes;
  const history = () => ({job_id:id,status:"COMPLETED",result_saved:saved,expires_at:expiry,page_count:1});
  await context.route("**/*", async route => {
    const req = route.request();
    const url = new URL(req.url());
    const path = url.pathname;
    if (url.origin !== origin) { faults.push("external request"); return route.abort(); }
    if (!path.startsWith("/api/") && path !== "/object") return route.continue();
    if (path !== "/object") assert.ok(req.headers()["x-client-id"]);
    const json = data => route.fulfill({json:data});
    if (path.endsWith("/mask-types")) {
      maskTypesRequest = route;
      return;
    }
    if (path.endsWith("/jobs") && req.method() === "POST") {
      posts++;
      const form = await new Response(req.postDataBuffer(), {headers:{"content-type":req.headers()["content-type"]}}).formData();
      const file = form.get("file");
      assert.equal(file.name, "upload");
      if (!pdf) assert.ok(!Buffer.from(await file.arrayBuffer()).includes(Buffer.from("Exif\0\0")));
      if (rrn) return json({
        job_id:id, file_type:"IMAGE", page_count:1, pages:[{page:1,width:800,height:400}],
        detections:[{id:"r1",type:"RRN",page:1,polygon:box(370,200,260,50),parts:{back:box(500,200,130,50)}}],
        text_boxes:[],summary:{detected_count:1}
      });
      if (large) assert.ok(file.size <= 4 * 1024 ** 2);
      const dims = pdf ? [[842,595],[495,742]] : large ? [[2400,1600]] : [[600,800]];
      return json({job_id:id,file_type:pdf?"PDF":"IMAGE",page_count:dims.length,
        pages:dims.map(([width,height],i)=>({page:i+1,width,height})),
        detections:dims.map((_,i)=>({id:"d"+i,type:"PHONE",page:i+1,
          polygon:pdf ? (i===0 ? box(714,95,32,300) : box(94,96,350,32)) : box(40,50,80,80)})),
        text_boxes:large ? [] : dims.flatMap((_,i)=>[
          {id:"a",page:i+1,polygon:box(245,370,110,60)},
          {id:"b",page:i+1,polygon:box(365,370,70,60)},
          {id:"overlap",page:i+1,polygon:box(55,60,40,40)}
        ]),summary:{detected_count:dims.length}});
    }
    if (path.endsWith("/upload-url")) return json({upload:{url:origin+"/object",fields:{key:"qa"}}});
    if (path === "/object" && req.method() === "POST") {
      const form = await new Response(req.postDataBuffer(),{headers:{"content-type":req.headers()["content-type"]}}).formData();
      savedBytes = Buffer.from(await form.get("file").arrayBuffer());
      objectBytes = savedBytes;
      return route.fulfill({status:204});
    }
    if (path.endsWith("/complete")) { saved = true; return json({expires_at:expiry}); }
    if (path.endsWith("/jobs")) return json({jobs:deleted ? [] : [history(),{...history(),job_id:"expired",is_expired:true}]});
    if (path.endsWith("/result")) return json({download_url:origin+"/object",filename:"masked_ab12cd34.jpg"});
    if (path === "/object") return route.continue();
    if (req.method() === "DELETE") { deleted = true; objectBytes = undefined; return route.fulfill({status:204}); }
    throw Error("Unexpected mock request");
  });
  try {
    await page.goto(origin);
    assert.ok(await page.locator("#btn-select-file").isDisabled());
    await capture("consent");
    await page.click("#about-link");
    await page.waitForURL(origin + "/about.html");
    const start = page.locator("main [data-try-waybill]");
    const startBox = await start.boundingBox();
    assert.ok(startBox.y + startBox.height <= viewport.height);
    await capture("about");
    const maskColor = () => page.locator(".waybill dd span").first().evaluate(el => getComputedStyle(el).backgroundColor);
    const masked = await maskColor();
    const recipient = page.getByText("김가상", {exact:true});
    assert.ok(await recipient.isHidden());
    await page.getByText("원본", {exact:true}).click();
    assert.notEqual(await maskColor(), masked);
    assert.ok(await recipient.isVisible());
    await capture("about-original");
    await page.keyboard.press("ArrowRight");
    assert.equal(await maskColor(), masked);
    await page.locator("summary").last().click();
    assert.ok(await page.locator("details").last().locator("p").first().isVisible());
    await page.getByRole("link", {name:"내 파일로 시작하기"}).click();
    await page.waitForURL(origin + "/");
    assert.ok(await page.locator("#disclaimer-section").isVisible());
    assert.equal(await page.locator("#btn-mock-preview").count(),0);
    assert.ok(await page.locator("#upload-section").isHidden());
    await page.click("#btn-history");
    await page.waitForSelector(".history-item");
    assert.ok(await page.locator("#disclaimer-section").isHidden());
    await page.click("#btn-close-history");
    assert.ok(await page.locator("#upload-section").isHidden());
    await page.check("#chk-disclaimer");
    await page.click("#btn-accept-disclaimer");
    const picker = page.locator("#btn-select-file");
    assert.ok(await picker.isDisabled(), "consent alone must not enable upload");
    await maskTypesRequest.fulfill({json:{mask_types:types}});
    const firstFile = resolve(dataset,"10_exif_rotated.jpg");
    const chooseFirstFile = async () => {
      const chosen = page.waitForEvent("filechooser");
      await picker.click();
      await (await chosen).setFiles(firstFile);
      await page.waitForSelector("#file-summary:not(.hidden)");
      assert.ok(await page.locator("#btn-start-detect").isEnabled());
    };
    await chooseFirstFile();
    assert.equal(await page.locator("#mask-type-grid input").count(),1);
    await page.click("#btn-clear-file");
    const pending = page.waitForRequest(request=>request.url().endsWith("/mask-types"));
    await page.reload();
    await pending;
    assert.ok(await picker.isDisabled(), "returning visitors must also wait for defaults");
    // Leave the second request unanswered. Local defaults must unlock the first file.
    await chooseFirstFile();
    for (const code of ["LICENSE", "MEMBER_ID", "TRACKING"]) {
      assert.ok(await page.locator('#mask-type-grid input[value="' + code + '"]').isChecked());
    }
    for (const code of ["AGE","BODY_INFO","MONEY","OCCUPATION","ORGANIZATION","SCHEDULE"]) {
      assert.equal(await page.locator('#mask-type-grid input[value="' + code + '"]').isChecked(),false);
    }
    assert.ok(await page.locator('#mask-type-grid input[value="PHONE"]').isChecked());
    assert.equal(await page.locator('#mask-type-grid input[value="BIRTH_DATE"]').isChecked(),true);
    await capture("file");
    const popup = page.waitForEvent("popup");
    await page.click("#about-link");
    const about = await popup;
    await about.waitForURL(origin + "/about.html");
    await about.close();
    assert.ok(await page.locator("#btn-start-detect").isEnabled());
    await page.click("#btn-clear-file");
    await capture("upload");
    await page.click("#btn-deselect-all-types");
    assert.ok(await page.locator("#mask-warning").isVisible());
    assert.ok(await page.locator("#rrn-mode-group input").first().isDisabled());
    await page.click("#btn-select-all-types");
    assert.ok(await page.locator("#mask-warning").isHidden());
    await chooseFirstFile();
    await page.setInputFiles("#file-input",resolve(dataset,"12_fake_extension.jpg"));
    await page.waitForSelector("#error-banner:not(.hidden)");
    for (const [name,code] of [["12_encrypted.pdf","ENCRYPTED_PDF"],["12_over_11pages.pdf","TOO_MANY_PAGES"],["12_corrupted.png","CORRUPTED_FILE"]]) {
      await page.setInputFiles("#file-input",resolve(dataset,name));
      await page.waitForFunction(code=>document.querySelector("#error-banner").dataset.code === code,code);
      assert.ok(await page.locator("#btn-start-detect").isDisabled());
    }
    await page.setInputFiles("#file-input",resolve(dataset,"10_exif_rotated.jpg"));
    await page.click("#btn-start-detect");
    await page.waitForSelector("#result-type-list input");
    assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
    if (mobile) {
      await page.tap('button[data-panel="items"]');
      assert.ok(await page.locator("#item-panel").isVisible());
      await page.tap('button[data-panel="types"]');
    }
    await capture("editor");
    const canvas = page.locator("#preview-canvas");
    // Map document coordinates to CSS pixels, including scaled previews.
    const at = async (x,y,w=600,h=800) => {
      await canvas.scrollIntoViewIfNeeded();
      const b = await canvas.boundingBox();
      return [b.x+b.width*x/w,b.y+b.height*y/h];
    };
    const press = async (...args) => {
      const point = await at(...args);
      if (mobile) await page.touchscreen.tap(...point);
      else await page.mouse.click(...point);
    };
    const drag = async (x1,y1,x2,y2) => {
      const from = await at(x1,y1), to = await at(x2,y2);
      await page.mouse.move(...from);
      await page.mouse.down();
      await page.mouse.move(...to,{steps:5});
      await page.mouse.up();
    };
    const pixel = (x,y) => canvas.evaluate((c,[x,y])=>c.getContext("2d").getImageData(x,y,1,1).data[0],[x,y]);
    await press(300,400);
    assert.equal(await pixel(300,400),0);
    await press(300,400);
    assert.ok(await pixel(300,400)>200,"second press must remove the text mask");
    await page.click("#btn-undo");
    assert.equal(await pixel(300,400),0);
    await page.click("#btn-redo");
    assert.ok(await pixel(300,400)>200);
    await drag(225,345,450,455);
    await press(300,400);
    assert.deepEqual(await imagePixels(page,(await download(page)).data),[600,800,0,255,0]);
    await press(400,400);
    assert.ok(await pixel(400,400)>200);
    // A user mask on top of an automatic detection is removed first.
    await drag(35,45,115,120);
    await press(70,80);
    assert.equal(await pixel(70,80),0);
    assert.ok(await page.locator("#result-type-list input").isChecked());
    await press(70,80);
    assert.ok(await pixel(70,80)>200);
    await press(70,80);
    await page.uncheck("#result-type-list input");
    const off = await download(page);
    assert.ok((await imagePixels(page,off.data))[2] > 200);
    await page.check("#result-type-list input");
    await page.click("#btn-tool-rect");
    await drag(270,360,330,440);
    await page.click("#btn-tool-select");
    await press(300,400);
    assert.ok(await pixel(300,400)>200);
    await page.click("#btn-undo");
    await page.click("#btn-redo");
    assert.ok(await pixel(300,400)>200);
    await page.click("#btn-undo");
    await page.click("#btn-tool-brush");
    await drag(350,400,450,400);
    await page.click("#btn-tool-select");
    assert.equal(await pixel(400,400),0);
    await press(400,400);
    assert.ok(await pixel(400,400)>200);
    const on = await download(page);
    assert.equal(on.name,"masked_ab12cd34.jpg");
    assert.deepEqual(await imagePixels(page,on.data),[600,800,0,0,255]);
    assert.ok(!on.data.includes(Buffer.from("Exif\0\0")));
    assert.equal(posts,1);
    assert.equal(savedBytes,undefined);
    const hold = page.locator("#btn-hold-original");
    await hold.dispatchEvent("pointerdown");
    const previewChannel = () => canvas.evaluate(c => c.getContext("2d").getImageData(70,80,1,1).data[0]);
    assert.ok(await previewChannel() > 200);
    await hold.dispatchEvent("pointercancel");
    assert.equal(await previewChannel(),0);
    await hold.focus();
    await page.keyboard.down("Space");
    assert.ok(await previewChannel() > 200);
    await page.keyboard.up("Space");
    assert.equal(await previewChannel(),0);
    if (mobile) {
      await page.click("#btn-tool-brush");
      await canvas.scrollIntoViewIfNeeded();
      const area = await canvas.boundingBox();
      await page.touchscreen.tap(area.x+area.width/3,area.y+area.height/2);
      const stroke = await page.evaluate(async()=>{
        const {appState} = await import("/js/state.js");
        const edit = appState.edits.at(-1);
        return edit.kind === "STROKE" && Math.abs(edit.points[0][0]-200)<3 && Math.abs(edit.points[0][1]-400)<3;
      });
      assert.ok(stroke);
      await page.click("#btn-tool-select");
      await press(200,400);
      assert.ok(await pixel(200,400)>200);
    }
    await page.click("#btn-save-result");
    await page.waitForSelector("#btn-save-result.is-saved");
    assert.ok(savedBytes.equals(on.data),"stored object differs from masked download");
    await page.click("#btn-history");
    await page.waitForSelector(".history-item");
    await capture("history");
    assert.equal(await page.locator(".is-expired .badge--saved").count(),0);
    assert.equal(await page.locator(".is-expired button").count(),0);
    const again = page.waitForEvent("download");
    await page.getByRole("button",{name:"다시 받기",exact:true}).click();
    assert.ok((await readFile(await (await again).path())).equals(on.data),"retrieved object differs from masked download");
    page.once("dialog",dialog=>dialog.accept());
    await page.getByRole("button",{name:"삭제",exact:true}).click();
    await page.click("#btn-refresh-history");
    await page.waitForSelector(".history-empty");
    assert.ok(deleted);
    await page.click("#btn-close-history");
    await page.click("#btn-new-file");
    assert.equal(await canvas.evaluate(c=>c.width),0);
    pdf = true;
    await page.setInputFiles("#file-input",resolve(dataset,"06_rotated_cropbox.pdf"));
    await page.click("#btn-start-detect");
    await page.waitForSelector("#result-type-list input:visible");
    await capture("pdf");
    // Wait for the asynchronous PDF render, not just the page indicator.
    const waitPdfMask = (landscape, masked) => page.waitForFunction(([wide,black])=>{
      const c = document.querySelector("#preview-canvas");
      if ((c.width > c.height) !== wide) return false;
      const x = 300*c.width/(wide ? 842 : 495);
      const y = 400*c.height/(wide ? 595 : 742);
      const [red,,,alpha] = c.getContext("2d").getImageData(x,y,1,1).data;
      return alpha === 255 && (black ? red === 0 : red > 200);
    },[landscape,masked]);
    await press(300,400,842,595);
    await waitPdfMask(true,true);
    await page.click("#btn-next-page");
    await page.waitForFunction(()=>document.querySelector("#page-indicator").textContent.startsWith("2 / 2"));
    await waitPdfMask(false,false);
    await press(300,400,495,742);
    await waitPdfMask(false,true);
    await press(300,400,495,742);
    await waitPdfMask(false,false);
    await page.click("#btn-prev-page");
    await waitPdfMask(true,true);
    await press(300,400,842,595);
    await waitPdfMask(true,false);
    const out = await download(page);
    assert.equal(out.name,"masked_ab12cd34.pdf");
    const parsed = await PDFDocument.load(out.data);
    assert.deepEqual(parsed.getPages().map(p=>[p.getWidth(),p.getHeight()]),[[842,595],[495,742]]);
    for (const p of parsed.getPages()) {
      const resources = p.node.Resources();
      assert.equal(resources.lookup(PDFName.of("XObject")).keys().length,1);
      assert.equal(resources.lookup(PDFName.of("Font"))?.keys().length || 0,0);
    }
    const checks = await page.evaluate(async bytes=>{
      const doc = await window.pdfjsLib.getDocument({data:Uint8Array.from(bytes)}).promise;
      const results = [];
      for (let i=1;i<=doc.numPages;i++) {
        const p = await doc.getPage(i);
        const v = p.getViewport({scale:1});
        const c = document.createElement("canvas");
        c.width=v.width; c.height=v.height;
        const ctx = c.getContext("2d");
        await p.render({canvasContext:ctx,viewport:v}).promise;
        const at = i===1 ? [725,120] : [125,117];
        results.push([(await p.getTextContent()).items.length,ctx.getImageData(...at,1,1).data[0],ctx.getImageData(20,20,1,1).data[0]]);
      }
      return {results,attachments:await doc.getAttachments()};
    },Array.from(out.data));
    assert.deepEqual(checks,{results:[[0,0,255],[0,0,255]],attachments:null});
    await page.click("#btn-new-file");
    pdf = false;
    large = true;
    await page.setInputFiles("#file-input",largePath);
    await page.click("#btn-start-detect");
    await page.waitForSelector("#result-type-list input:visible");
    const resized = await download(page);
    assert.ok(!resized.data.includes(Buffer.from("Exif\0\0")));
    objectBytes = resized.data;
    const sample = await page.evaluate(async ()=>{
      const image = await createImageBitmap(await (await fetch("/object")).blob());
      const c = document.createElement("canvas");
      const ctx = c.getContext("2d");
      ctx.drawImage(image,-140,-110);
      return [image.width,image.height,ctx.getImageData(0,0,1,1).data[0]];
    });
    objectBytes = undefined;
    assert.deepEqual(sample,[3600,2400,0]);
    await page.click("#btn-new-file");
    rrn = true;
    const png = await page.evaluate(() => {
      const c = document.createElement("canvas");
      c.width = 800;
      c.height = 400;
      const ctx = c.getContext("2d");
      ctx.fillStyle = "white";
      ctx.fillRect(0, 0, c.width, c.height);
      return c.toDataURL().split(",")[1];
    });
    await page.setInputFiles("#file-input",{name:"rrn.png", mimeType:"image/png", buffer:Buffer.from(png,"base64")});
    await page.click("#btn-start-detect");
    await page.waitForSelector('input[name="resultRrnMode"]:visible');
    const frontPixel = async () => {
      const result = await download(page);
      assert.ok(result.name.endsWith(".png"));
      return page.evaluate(async bytes=>{
        const img = await createImageBitmap(new Blob([Uint8Array.from(bytes)]));
        const c = document.createElement("canvas");
        const ctx = c.getContext("2d");
        ctx.drawImage(img,-400,-228);
        return ctx.getImageData(0,0,1,1).data[0];
      },Array.from(result.data));
    };
    assert.ok(await frontPixel() > 200);
    await page.check('input[name="resultRrnMode"][value="FULL"]');
    assert.equal(await frontPixel(),0);
    if (mobile) await page.tap('button[data-panel="items"]');
    await page.uncheck("#detection-item-list input >> nth=0");
    assert.ok(!(await page.locator("#result-type-list input[type=checkbox]").isChecked()));
    assert.ok(await frontPixel() > 200);
    await page.click("#btn-new-file");
    await page.goto(origin+"/slides");
    for (let i=0;i<5;i++) {
      assert.equal(await page.locator("section:visible").count(),1);
      assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
      assert.equal(await page.locator("#counter").innerText(),(i+1)+" / 5");
      if (i<4) await page.keyboard.press("ArrowRight");
    }
    await page.click("#prev");
    assert.equal(await page.locator("#counter").innerText(),"4 / 5");
    const printed = await PDFDocument.load(await page.pdf({preferCSSPageSize:true}));
    assert.equal(printed.getPageCount(),5);
    assert.deepEqual(await page.evaluate(()=>Object.keys(localStorage).sort()),["pii_masking_client_id","pii_masking_disclaimer_accepted"]);
    assert.deepEqual(faults,[]);
    console.log(`PASS ${viewport.width}x${viewport.height} consent, validation, editor, toggles, JPEG, PDF, storage lifecycle, privacy`);
  } finally { await context.close(); }
}
let browser;
const temp = await mkdtemp(resolve(tmpdir(),"mask-qa-"));
const largePath = resolve(temp,"large.jpg");
try {
  execFileSync(process.env.QA_PYTHON || "python",[resolve(here,"large_fixture.py"),largePath]);
  browser = await chromium.launch({channel:process.env.QA_CHANNEL || "msedge",headless:true});
  console.log("Chromium engine",browser.version());
  for (const viewport of [{width:1440,height:900},{width:390,height:844}]) {
    await waybillScenario(browser,viewport);
    await scenario(browser,viewport);
  }
} finally { await browser?.close(); server.close(); await rm(temp,{recursive:true,force:true}); }
