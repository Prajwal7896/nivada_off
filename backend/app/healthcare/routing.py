"""Shortest-path helper for an explicitly supplied road graph (nonnegative distance weights)."""
import heapq
import math


class InvalidRoadGraph(ValueError):
    pass


def shortest_route(graph: dict, source, destination):
    if not isinstance(graph, dict) or source not in graph or destination not in graph:
        raise InvalidRoadGraph("Graph must contain both route endpoints")
    for node, edges in graph.items():
        if not isinstance(edges, (list, tuple)):
            raise InvalidRoadGraph(f"Edges for {node!r} must be a list")
        for edge in edges:
            if not isinstance(edge, (list, tuple)) or len(edge) != 2:
                raise InvalidRoadGraph("Each edge must contain a destination and weight")
            neighbor, weight = edge
            if neighbor not in graph:
                raise InvalidRoadGraph(f"Edge points to unknown node {neighbor!r}")
            if not isinstance(weight, (int, float)) or not math.isfinite(weight) or weight < 0:
                raise InvalidRoadGraph("Edge weights must be finite nonnegative numbers")
    distances = {source: 0.0}
    previous = {}
    queue = [(0.0, 0, source)]
    sequence = 1
    while queue:
        distance, _, node = heapq.heappop(queue)
        if distance != distances.get(node):
            continue
        if node == destination:
            break
        for neighbor, weight in graph[node]:
            candidate = distance + float(weight)
            if candidate < distances.get(neighbor, math.inf):
                distances[neighbor] = candidate
                previous[neighbor] = node
                heapq.heappush(queue, (candidate, sequence, neighbor))
                sequence += 1
    if destination not in distances:
        return None
    path = [destination]
    while path[-1] != source:
        path.append(previous[path[-1]])
    path.reverse()
    return {"nodes": path, "distance": distances[destination]}
