// 一键修复 KiCad 工程导入嘉立创 EDA 专业版后的常见遗留 Bug
// 用法：cmd /c "lceda-pro invoke --session <SESSION_ID> --code-file <本脚本正斜杠路径> 2>&1"

const sleep = ms => new Promise(r => setTimeout(r, ms));

const pcbs = await eda.dmt_Pcb.getAllPcbsInfo();
const pages = await eda.dmt_Schematic.getAllSchematicPagesInfo();
if (!pcbs || pcbs.length === 0) {
  throw new Error('当前工程未找到 PCB 文档，请确认已打开目标工程窗口');
}

// 1. 激活 PCB，检测并成对还原 KiCad 导入器将过孔内径/外径规则写反的 Bug
await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
await sleep(400);

const current = await eda.pcb_Drc.getCurrentRuleConfiguration();
const viaForm = current?.config?.Physics?.['Via Size']?.viaSize?.form;
let viaRuleFixed = false;
const viaBefore = viaForm ? { ...viaForm } : null;

if (
  viaForm &&
  (viaForm.viaInnerdiameterMin > viaForm.viaOuterdiameterMin ||
    viaForm.viaInnerdiameterDefault > viaForm.viaOuterdiameterDefault)
) {
  // 先将导入器反置的 Min / Default / Max 内外径成对交换还原，保留用户或原工程自定义的合理上限
  const origInnerMin = viaForm.viaInnerdiameterMin;
  const origInnerDef = viaForm.viaInnerdiameterDefault;
  const origInnerMax = viaForm.viaInnerdiameterMax;
  const origOuterMin = viaForm.viaOuterdiameterMin;
  const origOuterDef = viaForm.viaOuterdiameterDefault;
  const origOuterMax = viaForm.viaOuterdiameterMax;

  viaForm.viaInnerdiameterMin = Math.max(0.29972, Math.min(origInnerMin, origOuterMin));
  viaForm.viaOuterdiameterMin = Math.max(0.45, Math.max(origInnerMin, origOuterMin));

  const swappedInnerDef = Math.min(origInnerDef, origOuterDef);
  const swappedOuterDef = Math.max(origInnerDef, origOuterDef);
  viaForm.viaInnerdiameterDefault = swappedInnerDef >= viaForm.viaInnerdiameterMin ? swappedInnerDef : 0.3048;
  viaForm.viaOuterdiameterDefault = swappedOuterDef >= viaForm.viaOuterdiameterMin ? swappedOuterDef : 0.6096;

  viaForm.viaInnerdiameterMax = Math.max(viaForm.viaInnerdiameterDefault, Math.min(origInnerMax, origOuterMax, 6.2992));
  viaForm.viaOuterdiameterMax = Math.max(viaForm.viaOuterdiameterDefault, origInnerMax, origOuterMax, 9.99998);

  viaRuleFixed = await eda.pcb_Drc.overwriteCurrentRuleConfiguration(current.config);
}

const viaAfter = viaForm ? { ...viaForm } : null;

// 2. 重建全板覆铜（消除导入或添加泪滴后铜皮未避让引起的间距报错）
const pourRes = await eda.pcb_PrimitivePour.rebuildAllCopperRegions();
const pourRebuiltCount = Array.isArray(pourRes) ? pourRes.length : (pourRes ? 1 : 0);

// 3. 采集 PCB 全部元件的 位号 -> 工程库封装 映射
const pcbComps = await eda.pcb_PrimitiveComponent.getAll();
const pcbMap = {};
for (const c of (pcbComps || [])) {
  const des = c.getState_Designator();
  const fp = c.getState_Footprint();
  if (des && fp && fp.uuid) {
    pcbMap[des] = { uuid: fp.uuid, libraryUuid: fp.libraryUuid, name: fp.name };
  }
}

let pwrDeleted = 0;
let bindOk = 0;
const bindErrors = [];
const conflicts = [];
let schDrcPassed = null;
let pinDiffCount = null;
let fpDiffCount = null;
let schNetSource = 'skipped';

// 4. 若工程包含原理图，执行 PWR_FLAG 清理、工程库封装回写与逐引脚网表核验
if (pages && pages.length > 0) {
  const devToFps = {};

  for (const page of pages) {
    await eda.dmt_EditorControl.openDocument(page.uuid);
    await sleep(400);
    const schComps = await eda.sch_PrimitiveComponent.getAll();

    const pagePwrIds = [];
    for (const c of (schComps || [])) {
      const type = c.getState_ComponentType();
      const name = c.getState_Name() || '';
      const net = c.getState_Net() || '';
      if (type === 'netflag' && (name.includes('PWR_FLAG') || net.includes('PWR_FLAG'))) {
        pagePwrIds.push(c.getState_PrimitiveId());
        continue;
      }
      if (type !== 'part') continue;
      const des = c.getState_Designator();
      const comp = c.getState_Component();
      const pcbFp = pcbMap[des];
      if (comp?.uuid && pcbFp) {
        if (!devToFps[comp.uuid]) devToFps[comp.uuid] = {};
        // 按封装名去重；同名不同副本 UUID 属于 KiCad 导入重复实例，取首个即可
        devToFps[comp.uuid][pcbFp.name] = pcbFp;
      }
    }

    if (pagePwrIds.length > 0) {
      const delOk = await eda.sch_PrimitiveComponent.delete(pagePwrIds);
      if (delOk) pwrDeleted += pagePwrIds.length;
    }
  }

  // 仅对无封装名冲突的器件定义执行回写，避免误覆写不同封装的共用符号
  for (const [devUuid, nameMap] of Object.entries(devToFps)) {
    const fps = Object.values(nameMap);
    if (fps.length > 1) {
      conflicts.push({ devUuid, footprintNames: Object.keys(nameMap) });
      continue;
    }
    const fp = fps[0];
    try {
      const ok = await eda.lib_Device.modify(
        devUuid,
        fp.libraryUuid,
        undefined,
        undefined,
        { footprint: { uuid: fp.uuid, libraryUuid: fp.libraryUuid } }
      );
      if (ok) bindOk++;
      else bindErrors.push({ devUuid, fp: fp.name, reason: 'modify returned false' });
    } catch (err) {
      bindErrors.push({ devUuid, fp: fp.name, reason: String(err?.message || err) });
    }
  }

  await sleep(400);
  schDrcPassed = await eda.sch_Drc.check(false, true);

  // 逐引脚核对原理图与 PCB 网表电气一致性（优先探测新接口 sch_ManufactureData.getNetlistFile，兼容回退 sch_Netlist.getNetlist）
  let schNetRaw = null;
  schNetSource = 'unavailable';
  if (typeof eda.sch_ManufactureData?.getNetlistFile === 'function') {
    try {
      const f = await eda.sch_ManufactureData.getNetlistFile('netlist_check', 'JLCEDA');
      if (f && typeof f.text === 'function') {
        const txt = await f.text();
        if (txt && txt.trim().startsWith('{')) {
          schNetRaw = txt;
          schNetSource = 'sch_ManufactureData.getNetlistFile';
        }
      }
    } catch (err) {
      bindErrors.push({ stage: 'sch_ManufactureData.getNetlistFile', reason: String(err?.message || err) });
    }
  }
  if (!schNetRaw && typeof eda.sch_Netlist?.getNetlist === 'function') {
    schNetRaw = await eda.sch_Netlist.getNetlist();
    schNetSource = 'sch_Netlist.getNetlist';
  }
  await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
  await sleep(500);
  const pcbNetRaw = await eda.pcb_Net.getNetlist();

  if (typeof schNetRaw === 'string' && typeof pcbNetRaw === 'string') {
    const schNet = JSON.parse(schNetRaw);
    const pcbNet = JSON.parse(pcbNetRaw);
    let pDiff = 0;
    let fDiff = 0;
    for (const [uid, sc] of Object.entries(schNet.components || {})) {
      const pc = pcbNet.components?.[uid];
      if (!pc) {
        pDiff++;
        continue;
      }
      if (sc.props?.Footprint !== pc.props?.Footprint) fDiff++;
      const sp = sc.pins || {};
      const pp = pc.pins || {};
      const pins = new Set([...Object.keys(sp), ...Object.keys(pp)]);
      for (const p of pins) {
        if ((sp[p] || '') !== (pp[p] || '')) pDiff++;
      }
    }
    pinDiffCount = pDiff;
    fpDiffCount = fDiff;
  }
}

// 5. 回到 PCB 执行与界面 DRC 面板 100% 同源的双模式布尔验收（严禁仅凭 checkDetailed 空数组误报 0 错）
await eda.dmt_EditorControl.openDocument(pcbs[0].uuid);
await sleep(500);
const pcbDrcPassedNormal = await eda.pcb_Drc.check(true, false, false);
const pcbDrcPassedStrict = await eda.pcb_Drc.check(true, false, true);
const pcbDrcDetail = await eda.pcb_Drc.checkDetailed({ strict: false, showUI: true });

return {
  viaBefore,
  viaAfter,
  viaRuleFixed,
  pourRebuiltCount,
  pcbComponentCount: Object.keys(pcbMap).length,
  pwrFlagDeleted: pwrDeleted,
  deviceBindingsUpdated: bindOk,
  deviceBindingConflicts: conflicts,
  deviceBindingErrors: bindErrors,
  schDrcPassed,
  netlistDiff: { pinDiffCount, fpDiffCount, schNetSource },
  pcbDrcPassedNormal,
  pcbDrcPassedStrict,
  pcbDrcDetail: {
    state: pcbDrcDetail?.state,
    totalCount: pcbDrcDetail?.totalCount,
    failedItems: pcbDrcDetail?.failedItems,
    violations: (pcbDrcDetail?.violations || []).slice(0, 20),
  },
};
