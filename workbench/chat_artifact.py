#!/usr/bin/env python3
"""Publish chat HTML/map exhibits without starting a second workbench."""
import argparse
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.chat_artifacts import BASE, ArtifactStore
from app import amap


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--base', type=Path, default=BASE, help='工作台目录；测试时使用独立临时目录')
    commands = parser.add_subparsers(dest='command', required=True)
    for name in ('create-map', 'create-html', 'create-diagram', 'create-chart'):
        command = commands.add_parser(name)
        command.add_argument('--input', required=True, help='JSON 文件或 -（标准输入）')
    search = commands.add_parser('search-map')
    search.add_argument('--keywords', default='')
    search.add_argument('--poi-id', default='', help='已确认的高德地点编号')
    search.add_argument('--scene', choices=['auto', 'place', 'explore'], default='auto')
    search.add_argument('--location', help='周边搜索中心：经度,纬度')
    search.add_argument('--center-name', default='')
    reference = search.add_mutually_exclusive_group()
    reference.add_argument('--user-location', choices=['phone', 'computer'], help='读取已同步的有效设备位置作为距离参照，不改变搜索范围')
    reference.add_argument('--reference-location', help='已确认参照点的高德坐标：经度,纬度；不改变搜索范围')
    search.add_argument('--reference-name', default='', help='指定参照点名称，例如家、公司、杭州东站')
    search.add_argument('--radius', type=int, default=3000)
    search.add_argument('--city', default='')
    search.add_argument('--title', default='')
    search.add_argument('--limit', type=int, default=6)
    query = commands.add_parser('query')
    query.add_argument('--tool', required=True, choices=sorted(amap.READ_TOOLS))
    query.add_argument('--arguments', required=True, help='JSON 对象')
    query.add_argument('--output', type=Path, help='将完整结果写入文件，保留路线几何数据')
    route = commands.add_parser('route-map', help='一次查询并发布驾车、公交和适合距离的步行方案')
    route.add_argument('--input', required=True, help='含 destination、可选 origin/preferred_mode 的 JSON 文件或 -')
    args = parser.parse_args()
    if args.command == 'query':
        result = amap.query(args.tool, json.loads(args.arguments), args.base)
        if args.output:
            args.output.write_text(json.dumps(result, ensure_ascii=False), encoding='utf-8')
            result = {'ok': True, 'file': str(args.output), 'tool': args.tool}
    else:
        if args.command == 'route-map':
            from app.route_planner import plan_routes
            arguments = json.loads(sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8-sig'))
            payload = plan_routes(arguments, args.base)
        elif args.command == 'search-map':
            payload = amap.search_map(vars(args), args.base)
        else:
            payload = json.loads(sys.stdin.read() if args.input == '-' else Path(args.input).read_text(encoding='utf-8-sig'))
            if not isinstance(payload, dict):
                raise ValueError('输入必须为 JSON 对象')
            payload['kind'] = args.command.removeprefix('create-')
        result = ArtifactStore(args.base).create(payload)
    print(json.dumps(result, ensure_ascii=False))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, RuntimeError, OSError) as exc:
        print(json.dumps({'error': str(exc)}, ensure_ascii=False))
        sys.exit(1)
