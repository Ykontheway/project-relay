"""Deterministic local demo data for the M3 web workbench."""
from .governance import ProjectWorkspace


FIXED_TIME = '2026-12-30T10:00:00+08:00'


def build_demo_workspace():
    ws = ProjectWorkspace(clock=lambda: FIXED_TIME)

    ws.create_project('alice', 'catalog', '图书目录协作', goal='让读者按多个兴趣快速找到书，同时保持导出行为稳定。')
    ws.add_member('alice', 'catalog', 'bob', ['developer', 'owner'])
    ws.add_member('alice', 'catalog', 'carol', ['qa', 'acceptor'])

    exploration = ws.add_stage('alice', 'catalog', '探索与开发')['stage_id']
    review = ws.add_stage('alice', 'catalog', '交验期')['stage_id']
    ws.set_current_stage('alice', 'catalog', exploration)

    filters = ws.add_deliverable(
        'alice', 'catalog', '多标签筛选',
        stage_id=exploration, owner_id='bob', acceptor_id='carol',
        due_date='2027-01-08', criteria='支持多标签并集筛选；空选、单选和组合筛选结果正确。',
    )['deliverable_id']
    ws.create_task('bob', 'catalog', '实现筛选状态与查询参数', deliverable_id=filters, assignee_id='bob')
    ws.add_fact(
        'bob', 'catalog', 'deliverable', filters,
        '组合筛选与空态用例已在本地通过，等待测试复验。',
        evidence=['local-test-run:22-tests'],
    )
    ws.add_progression_rule(
        'alice', 'catalog', 'submit_for_acceptance', 'qa',
        '提交验收前必须有 QA 角色的复验事实和证据。', require_evidence=True,
    )
    ws.add_fact(
        'carol', 'catalog', 'deliverable', filters,
        'QA 已复验组合筛选、空选和回归用例，同意进入人工验收。',
        evidence=['qa-checklist:C1-C8'],
    )
    ws.submit_for_acceptance('bob', 'catalog', filters, summary='开发与 QA 复验完成，提交产品验收。')

    export = ws.add_deliverable(
        'alice', 'catalog', '导出行为保持不变',
        stage_id=review, owner_id='bob', acceptor_id='carol',
        due_date='2027-01-12', criteria='本期筛选改动不改变导出范围；若调整需单独确认。',
    )['deliverable_id']
    ws.set_current_stage('alice', 'catalog', review)
    point = f'deliverable:{export}:due_date'
    ws.lock_control_point('alice', 'catalog', point, '进入交验期，承诺日期变更需负责人确认。', stage_id=review)
    ws.add_fact(
        'bob', 'catalog', 'deliverable', export,
        '排查发现筛选状态会传入导出请求，需要确认是否属于本期范围变化。',
    )
    ws.propose_due_date(
        'bob', 'catalog', export, '2027-01-15',
        '若导出跟随筛选，需要补充导出回归；申请顺延三天或明确本期不改导出。',
    )

    ws.create_project('bob', 'mobile-walkthrough', '移动端走查')
    ws.add_member('bob', 'mobile-walkthrough', 'alice', ['reviewer'])
    ws.add_fact('bob', 'mobile-walkthrough', 'project', 'mobile-walkthrough', '已记录两个主要页面的走查问题。')

    return ws
