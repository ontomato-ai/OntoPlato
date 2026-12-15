<template>
  <section class="ontology-manager-skeleton" :aria-label="$t('正在加载本体管理器')">
    <div class="manager-skeleton__toolbar">
      <span class="manager-skeleton__title manager-skeleton__title--short" />
      <span class="manager-skeleton__status" />
      <span class="manager-skeleton__context" />
      <span class="manager-skeleton__context manager-skeleton__context--wide" />
      <div class="manager-skeleton__actions">
        <span />
      </div>
    </div>

    <div class="manager-skeleton__body">
      <aside class="manager-skeleton__primary">
        <span class="manager-skeleton__title" />
        <span class="manager-skeleton__label" />
        <span v-for="item in 3" :key="`asset-${item}`" class="manager-skeleton__nav-row" />
        <span class="manager-skeleton__label manager-skeleton__label--second" />
        <span v-for="item in 3" :key="`lifecycle-${item}`" class="manager-skeleton__nav-row" />
      </aside>

      <aside class="manager-skeleton__resources">
        <span class="manager-skeleton__title manager-skeleton__title--medium" />
        <span class="manager-skeleton__line manager-skeleton__line--muted" />
        <span class="manager-skeleton__search" />
        <div v-for="item in 7" :key="item" class="manager-skeleton__tree-row">
          <span class="manager-skeleton__tree-icon" />
          <span class="manager-skeleton__line" :class="{ 'manager-skeleton__line--short': item % 3 === 0 }" />
        </div>
      </aside>

      <main class="manager-skeleton__governance">
        <span class="manager-skeleton__breadcrumb" />
        <div class="manager-skeleton__heading-row">
          <div>
            <span class="manager-skeleton__heading" />
            <span class="manager-skeleton__line manager-skeleton__line--wide" />
          </div>
          <span class="manager-skeleton__status-pill" />
        </div>
        <section class="manager-skeleton__form">
          <span v-for="item in 6" :key="`field-${item}`" class="manager-skeleton__field">
            <i />
            <b />
          </span>
        </section>
        <div class="manager-skeleton__section-heading" />
        <section class="manager-skeleton__cards">
          <span v-for="item in 3" :key="`status-${item}`" class="manager-skeleton__card"><i /><b /><em /></span>
        </section>
        <div class="manager-skeleton__section-heading manager-skeleton__section-heading--small" />
        <section class="manager-skeleton__table">
          <span v-for="item in 3" :key="`relation-${item}`" />
        </section>
      </main>
    </div>
  </section>
</template>

<style scoped>
.ontology-manager-skeleton { position: absolute; inset: 0; z-index: 5; min-height: 100%; background: #f6f8fb; pointer-events: none; }
.manager-skeleton__toolbar { display: grid; grid-template-columns: auto auto minmax(140px, .7fr) minmax(220px, 1.2fr) auto; min-height: 50px; align-items: center; gap: 12px; padding: 6px 24px; border-bottom: 1px solid #e3e8f0; background: #fff; }
.manager-skeleton__body { display: grid; grid-template-columns: 218px 260px minmax(0, 1fr); height: calc(100vh - 112px); min-height: 560px; margin: 10px 24px 24px; border: 1px solid #e3e8f0; border-radius: 8px; background: #fff; overflow: hidden; }
.manager-skeleton__primary, .manager-skeleton__resources, .manager-skeleton__governance { min-width: 0; padding: 20px 14px; overflow: hidden; }
.manager-skeleton__primary { border-right: 1px solid #e3e8f0; background: #fff; }.manager-skeleton__resources { border-right: 1px solid #e3e8f0; background: #fff; }.manager-skeleton__governance { padding: 26px; }
.manager-skeleton__title, .manager-skeleton__label, .manager-skeleton__line, .manager-skeleton__search, .manager-skeleton__heading, .manager-skeleton__status, .manager-skeleton__context, .manager-skeleton__breadcrumb, .manager-skeleton__status-pill, .manager-skeleton__actions span, .manager-skeleton__nav-row, .manager-skeleton__tree-icon, .manager-skeleton__section-heading, .manager-skeleton__field, .manager-skeleton__card, .manager-skeleton__table span { position: relative; display: block; overflow: hidden; border-radius: 5px; background: #e8edf4; }
.manager-skeleton__title::after, .manager-skeleton__label::after, .manager-skeleton__line::after, .manager-skeleton__search::after, .manager-skeleton__heading::after, .manager-skeleton__status::after, .manager-skeleton__context::after, .manager-skeleton__breadcrumb::after, .manager-skeleton__status-pill::after, .manager-skeleton__actions span::after, .manager-skeleton__nav-row::after, .manager-skeleton__tree-icon::after, .manager-skeleton__section-heading::after, .manager-skeleton__field::after, .manager-skeleton__card::after, .manager-skeleton__table span::after { content: ''; position: absolute; inset: 0; transform: translateX(-100%); background: linear-gradient(90deg, transparent, rgba(255,255,255,.76), transparent); animation: managerSkeletonShimmer 1.35s ease-in-out infinite; }
.manager-skeleton__title { width: 74%; height: 18px; margin-bottom: 20px; }.manager-skeleton__title--short { width: 104px; height: 20px; margin: 0; }.manager-skeleton__title--medium { width: 118px; }.manager-skeleton__status { width: 52px; height: 22px; }.manager-skeleton__context { width: 150px; height: 15px; }.manager-skeleton__context--wide { width: 280px; }.manager-skeleton__actions { display: flex; gap: 8px; }.manager-skeleton__actions span:first-child { width: 30px; height: 30px; border-radius: 50%; }
.manager-skeleton__label { width: 48px; height: 11px; margin: 0 10px 8px; }.manager-skeleton__label--second { margin-top: 24px; }.manager-skeleton__nav-row { width: 100%; height: 40px; margin-bottom: 3px; }.manager-skeleton__nav-row:nth-of-type(3n) { width: 88%; }.manager-skeleton__line { width: 82%; height: 11px; }.manager-skeleton__line--muted { width: 90%; height: 12px; margin: -10px 4px 15px; }.manager-skeleton__line--wide { width: 260px; height: 12px; margin-top: 8px; }.manager-skeleton__line--short { width: 58%; }.manager-skeleton__search { width: 100%; height: 34px; margin-bottom: 15px; border: 1px solid #dfe6ef; background: #fff; }.manager-skeleton__tree-row { display: grid; grid-template-columns: 18px minmax(0,1fr); align-items: center; gap: 8px; height: 38px; }.manager-skeleton__tree-icon { width: 13px; height: 13px; border-radius: 50%; }.manager-skeleton__breadcrumb { width: 150px; height: 11px; margin-bottom: 8px; }.manager-skeleton__heading-row { display: flex; align-items: flex-start; justify-content: space-between; gap: 15px; margin-bottom: 22px; }.manager-skeleton__heading { width: 120px; height: 27px; }.manager-skeleton__status-pill { width: 130px; height: 25px; }.manager-skeleton__form { display: grid; grid-template-columns: repeat(2, minmax(0,1fr)); border: 1px solid #e3e8f0; }.manager-skeleton__field { min-height: 64px; padding: 12px 14px; border-radius: 0; border-right: 1px solid #e3e8f0; border-bottom: 1px solid #e3e8f0; background: #fff; }.manager-skeleton__field:nth-child(2n) { border-right: 0; }.manager-skeleton__field i, .manager-skeleton__field b { display: block; height: 10px; border-radius: 999px; background: #e8edf4; }.manager-skeleton__field i { width: 62px; margin-bottom: 10px; }.manager-skeleton__field b { width: 76%; height: 13px; }.manager-skeleton__section-heading { width: 112px; height: 16px; margin: 25px 0 12px; }.manager-skeleton__section-heading--small { width: 96px; margin-top: 25px; }.manager-skeleton__cards { display: grid; grid-template-columns: repeat(3, minmax(0,1fr)); gap: 10px; }.manager-skeleton__card { min-height: 76px; padding: 12px; border: 1px solid #e3e8f0; background: #fafbfd; }.manager-skeleton__card i, .manager-skeleton__card b, .manager-skeleton__card em { display: block; height: 10px; margin-bottom: 9px; border-radius: 999px; background: #e8edf4; }.manager-skeleton__card i { width: 60%; }.manager-skeleton__card b { width: 88%; }.manager-skeleton__card em { width: 68%; margin-bottom: 0; }.manager-skeleton__table { border: 1px solid #e3e8f0; }.manager-skeleton__table span { height: 45px; border-radius: 0; border-bottom: 1px solid #edf0f4; background: #fff; }.manager-skeleton__table span:nth-child(2) { width: 92%; }.manager-skeleton__table span:last-child { border-bottom: 0; width: 84%; }
@keyframes managerSkeletonShimmer { to { transform: translateX(100%); } }
@media (max-width: 900px) { .manager-skeleton__toolbar { grid-template-columns: 1fr auto; }.manager-skeleton__context, .manager-skeleton__context--wide, .manager-skeleton__version { grid-column: 1 / -1; }.manager-skeleton__body { grid-template-columns: 1fr; margin: 10px 12px 18px; }.manager-skeleton__primary, .manager-skeleton__resources { border-right: 0; border-bottom: 1px solid #e3e8f0; }.manager-skeleton__governance { padding: 18px 14px; } }
@media (prefers-reduced-motion: reduce) { .manager-skeleton__title::after, .manager-skeleton__label::after, .manager-skeleton__line::after, .manager-skeleton__search::after, .manager-skeleton__heading::after, .manager-skeleton__status::after, .manager-skeleton__context::after, .manager-skeleton__breadcrumb::after, .manager-skeleton__status-pill::after, .manager-skeleton__actions span::after, .manager-skeleton__nav-row::after, .manager-skeleton__tree-icon::after, .manager-skeleton__section-heading::after, .manager-skeleton__field::after, .manager-skeleton__card::after, .manager-skeleton__table span::after { animation: none; } }
</style>
