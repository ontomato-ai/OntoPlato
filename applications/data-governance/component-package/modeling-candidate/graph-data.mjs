// Keep the rail's view-only key for ungrouped nodes out of the ontology.
const UNASSIGNED_DOMAIN = '__unassigned__';
const stringKey = value => value == null ? '' : String(value).trim();
const domainKey = item => stringKey(item?.domain ?? item?.domainId ?? item?.domain_id) || UNASSIGNED_DOMAIN;

export function graphSubset(graph, group) {
  if (!group) return graph;
  const selected = stringKey(group);
  const classes = (graph.classes || []).filter(c => domainKey(c) === selected);
  // Platform records can expose numeric endpoint IDs while ontology nodes use strings.
  // Canonicalize both sides here so a valid relationship is not dropped by the view filter.
  const ids = new Set(classes.map(c => stringKey(c.class_name)).filter(Boolean));
  const relationships = (graph.relationships || []).filter(e =>
    ids.has(stringKey(e.from_class ?? e.fromClass ?? e.fromclass))
    && ids.has(stringKey(e.to_class ?? e.toClass ?? e.toclass))
  );
  return {
    ...graph,
    classes,
    relationships,
    domains: (graph.domains || []).filter(d => stringKey(d.id) === selected),
  };
}

export function ontologyTree(groups, search = '') {
  const query = search.trim().toLowerCase();
  const match = (...names) => names.some(n => String(n ?? '').toLowerCase().includes(query));
  return groups.flatMap(d => {
    const children = d.objects.flatMap(c => {
      const all = match(d.name, c.class_name, c.class_alias);
      const attrs = c.attributes.filter(a => all || match(a.name, a.alias)).map(a => ({
        key: 'attr:' + a.key, nodeType: 'ontology-attribute', title: a.alias && a.alias !== a.name ? a.alias + ' · ' + a.name : a.name,
      }));
      return all || attrs.length ? [{ key: 'node:' + c.class_name, nodeType: 'ontology-object', title: c.class_alias || c.class_name, english: c.class_name, children: attrs }] : [];
    });
    return children.length ? [{ key: 'domain:' + d.key, nodeType: 'ontology-domain', title: d.name, stats: children.length + ' 对象', children }] : [];
  });
}

// Only consume platform list records. Never synthesize categories, sample counts or missing endpoints.
export function graphSnapshot(nodes, edges) {
  const states = [nodes, edges];
  if (states.some(s => s.status === 'forbidden')) return { message: '当前权限无法读取完整图谱' };
  if (states.some(s => s.status === 'loading')) return { message: '正在读取本体图谱…' };
  if (states.some(s => s.status !== 'empty' && (s.status !== 'ready' || !Array.isArray(s.value)))) return { message: '本体图谱读取失败' };
  if (nodes.status === 'empty' || !nodes.value.length) return { message: '当前可见范围内没有本体对象' };
  const domains = new Map();
  const classes = nodes.value.map(({ primaryKey, label, fields = {} }) => {
    const rawDomain = fields.domainId ?? fields.domain;
    const domain = stringKey(rawDomain);
    if (domain && !domains.has(domain)) {
      domains.set(domain, { id: domain, name: fields.domainName || domain, color: fields.domainColor });
    }
    return { ...fields, class_name: stringKey(primaryKey), class_alias: fields.showName || label || primaryKey, domain };
  });
  const keys = new Set(classes.map(row => stringKey(row.class_name)).filter(Boolean));
  const relationships = (edges.status === 'empty' ? [] : edges.value)
    .filter(({ fields }) => keys.has(stringKey(fields?.fromclass ?? fields?.fromClass)) && keys.has(stringKey(fields?.toclass ?? fields?.toClass)))
    .map(({ primaryKey, label, fields }) => ({ ...fields, relationship_key: primaryKey, relation_name: label || primaryKey, from_class: stringKey(fields.fromclass ?? fields.fromClass), to_class: stringKey(fields.toclass ?? fields.toClass) }));
  return { classes, relationships, domains: [...domains.values()] };
}
