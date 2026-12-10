export function clusterNodeAliases(nodes) {
  const matches = nodes.map(node => node.name.match(/^(.+)-([a-z])$/));
  if (!matches.every(match => match && match[1] === matches[0][1])) return new Map();
  return new Map(matches.map(([name, , suffix]) => [name, '节点 ' + suffix.toUpperCase()]));
}
