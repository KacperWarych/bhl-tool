"""Deterministic offline chat router. Only allowlisted tools can run.

Answers are extractive tool results, never model-generated operational advice.
This module is imported lazily so disabling chat cannot disable ordinary work.
"""
from __future__ import annotations

import json
import os
import re
import uuid

from .safety import assert_permitted


class CoordinatorAgent:
    def __init__(self, coordinator, actor, request_id):
        self.c, self.actor, self.request_id = coordinator, actor, request_id

    def call(self, tool, **arguments):
        """Closed dispatch: no getattr, SQL, file paths or assignment tools."""
        from .service import CoordinatorError
        handlers = {
            'task_status': self.task_status,
            'eligibility': self.eligibility,
            'propose_candidates': self.propose_candidates,
            'fuel_ledger': self.fuel_ledger,
            'escalation_queue': self.escalation_queue,
            'procedures_search': lambda question: self.c.search_procedures(self.actor, question),
            'capacity': self.capacity,
            'volunteers': self.volunteers,
            'needs_register': self.needs_register,
            'tasks_for_volunteer': self.tasks_for_volunteer,
        }
        try:
            if tool not in handlers:
                raise CoordinatorError('tool is not permitted; assignments require separate human acceptance')
            result = json.loads(json.dumps(handlers[tool](**arguments), default=dict))
            status = 'ok'
        except Exception as exc:
            # Audit failed/denied calls too; keep unrelated app operations usable.
            result = {'error': str(exc) if isinstance(exc, ValueError) else 'tool unavailable; use the ordinary app screens'}
            status = 'error'
        record = {'request_id': self.request_id, 'tool': tool, 'arguments': arguments,
                  'status': status, 'result': result}
        with self.c.conn:
            self.c._event(self.actor, 'agent.tool_called', 'agent', self.request_id, record)
        return record

    def task_status(self):
        fields = ('id', 'type_id', 'status', 'starts_at', 'ends_at', 'street', 'building',
                  'stairwell', 'site', 'origin', 'destination', 'assigned_volunteer_id')
        tasks = []
        for task in self.c.list_tasks():
            item = {key: task[key] for key in fields}
            item['members'] = ([dict(a) for a in self.c.current_assignments(task['id'])]
                               if task['status'] in ('assigned', 'in_progress') else [])
            item['addresses'] = [dict(a) for a in self.c.addresses(task['id'])]
            tasks.append(item)
        return {'tasks': tasks, 'queue': self.c.queue(),
                'pending_returns': [{'volunteer_id': v.id, 'return': dict(p)}
                    for v in self.c.list_volunteers() if (p := self.c.pending_return(v.id))]}

    def eligibility(self, task_id):
        r = self.c.check_eligibility(task_id)
        return {'task_id': task_id, 'ranking': r.ranking, 'excluded': r.excluded,
                'time_basis': 'planned task interval; acceptance and actual checkout recheck safety'}

    def propose_candidates(self, task_id):
        pid = self.c.propose(task_id, self.actor)
        row = self.c.latest_proposal(task_id)
        return {'task_id': task_id, 'proposal_id': pid, 'ranking': json.loads(row['ranking']),
                'excluded': json.loads(row['excluded']), 'assigned': False,
                'next_action': 'Staff review the task page and separately accept a candidate.'}

    def fuel_ledger(self):
        return {'balances': [self.c.fuel_balance()] + [self.c.fuel_balance(v.id) for v in self.c.list_volunteers()],
                'requests': self.c.fuel_requests(), 'delivery': 'Local HQ relay only; staff contact HQ by radio or phone.'}

    def escalation_queue(self):
        self.c.check_overdue()
        return {'overdue': self.c.active_alerts(), 'emergencies': self.c.escalations(),
                'delivery': 'Local relay only; staff contact recipients by radio or phone.'}

    def volunteers(self):
        """Read-only roster without contact details."""
        return {'volunteers': [{'id': v.id, 'name': v.name, 'skills': v.skills, 'availability': v.availability,
                                'vetting': v.vetting, 'languages': v.languages,
                                'cold_tolerance_hours': v.cold_tolerance_hours,
                                'can_carry_20kg': v.can_carry_20kg, 'can_climb_10_floors': v.can_climb_10_floors,
                                'home_street': v.home_street} for v in self.c.list_volunteers()],
                'note': 'skills map to true when verified by a document; contact details are not shown here.'}

    def tasks_for_volunteer(self, volunteer_id):
        from .planner import tasks_for_volunteer
        return tasks_for_volunteer(self.c, volunteer_id)

    def needs_register(self):
        """People who need help, most urgent first (read-only)."""
        self.c.check_needs()
        keep = ('id', 'name', 'address', 'category', 'health', 'age', 'floor', 'living_alone',
                'priority', 'status', 'last_checked_at')
        return {'needs': [{k: n.get(k) for k in keep} for n in self.c.list_needs()][:50],
                'limit': 'Local register only; a missing person is not evidence that nobody needs help.'}

    def capacity(self):
        needs = self.c.list_needs()
        return {'registered_volunteers': len(self.c.list_volunteers()), 'registered_needs': len(needs),
                'waiting_tasks': len(self.c.queue()),
                'needs_by_priority': [{'id': n['id'], 'priority': n['priority']} for n in needs],
                'limit': 'Counts are local records, not a throughput estimate. No check interval or safety rule changed.'}


def ask(coordinator, actor, question):
    from .service import CoordinatorError, _required_text
    actor = _required_text(actor, 'staff name')
    question = _required_text(question, 'question')
    if len(question) > 1000:
        raise CoordinatorError('question exceeds 1000 characters')
    assert_permitted(question)
    request_id = str(uuid.uuid4())
    if os.environ.get('BHL_AGENT', 'on').lower() == 'off':
        return {'status': 'unavailable', 'answer': 'Coordinator chat is disabled. Use Tasks, Queue, Fuel ledger and Procedures.',
                'tool_calls': [], 'request_id': request_id}
    agent = CoordinatorAgent(coordinator, actor, request_id)
    q = question.casefold()
    calls = []
    def call(tool, **args):
        record = agent.call(tool, **args)
        calls.append(record)
        return record['result'] if record['status'] == 'ok' else {}

    # Commands in chat never cross the human-approval boundary, even with IDs.
    if re.search(r'\b(accept|assign|approve|start|complete|resolve|przydziel|zatwierdź)\b', q):
        call('assignment_denied')
    elif any(word in q for word in ('sync', 'conflict between points', "mrs. k", 'runner arrives')):
        call('procedures_search', question='sync')
        call('escalation_queue')
    elif any(word in q for word in ('scale', '10,000', '10000', '400 volunteers', '48 h', 'stretch', 'capacity', 'drop')):
        call('capacity')
        call('procedures_search', question='capacity')
        call('escalation_queue')
    elif any(word in q for word in ('pair break', 'pair breaks', 'partner', 'sick', 'remaining addresses')):
        call('task_status')
        call('escalation_queue')
        call('procedures_search', question='pair')
    elif any(word in q for word in ('overdue', 'late', 'escalat', 'not answering', 'no answer')):
        call('escalation_queue')
    elif any(word in q for word in ('fuel', 'litre', 'liters', 'drivers', 'paliw')):
        call('fuel_ledger')
        status = call('task_status')
        for task in status.get('tasks', []):
            if task['type_id'] in ('MED-2', 'LOG-1', 'FOOD-5') and task['status'] in ('open', 'proposed'):
                call('eligibility', task_id=task['id'])
    elif any(word in q for word in ('who', 'kto', 'propos', 'candidate', 'can go', 'where', 'piotr', 'vetting')) or re.search(r'\b(?:SEN|MED|WAT|LOG|INFO|FOOD)-\d', question, re.I):
        status = call('task_status')
        tasks = [t for t in status.get('tasks', []) if t['status'] in ('open', 'proposed')]
        # Explicit IDs/types and addresses constrain selection. An ambiguous
        # address yields all matching instances with their separate time blocks.
        ids = re.findall(r'\b[\w]+-T\d+\b', question, re.I)
        types = re.findall(r'\b(?:SEN|MED|WAT|LOG|INFO|FOOD|HEAT|ORD)-\d\b', question, re.I)
        if ids:
            tasks = [t for t in tasks if t['id'].casefold() in {i.casefold() for i in ids}]
        elif types:
            tasks = [t for t in tasks if t['type_id'].casefold() in {i.casefold() for i in types}]
        else:
            located = [t for t in tasks if t['street'] and t['street'].casefold() in q]
            if located:
                tasks = [t for t in located if not re.search(r'\b\d+\b', q) or re.search(r'\b' + re.escape(t['building']) + r'\b', q)]
            elif 'who can go to ' in q:
                tasks = []  # never silently substitute another address
        for task in tasks:
            call('eligibility', task_id=task['id'])
            if 'propos' in q:
                call('propose_candidates', task_id=task['id'])
        if not tasks:
            call('procedures_search', question=question)
    elif any(word in q for word in ('status', 'queue', 'waiting', 'tasks')):
        call('task_status')
    else:
        call('procedures_search', question=question)
    result = {'status': 'answered', 'request_id': request_id,
              'answer': 'Tool results below. Proposals require separate human acceptance. Missing records are not evidence of safety.',
              'tool_calls': calls}
    with coordinator.conn:
        coordinator._event(actor, 'agent.answered', 'agent', request_id, {'question': question, **result})
    return result
