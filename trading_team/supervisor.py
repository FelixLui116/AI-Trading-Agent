"""Coordinate the six read-only analysis roles and surface handoff problems."""
import logging


class TeamSupervisor:
    def run(self, assignments):
        results = {}
        handoffs = []
        follow_up = []
        for role, dependencies, work in assignments:
            failed = [key for key in dependencies
                      if results[key]['status'] in ('ERROR', 'SKIPPED')]
            if failed:
                result = {'agent': role, 'status': 'SKIPPED',
                          'reasons': ['UPSTREAM_ROLE_FAILED']}
            else:
                try:
                    result = work(results)
                    if (result['agent'] != role or not isinstance(result['status'], str)
                            or not isinstance(result['reasons'], list)
                            or result.get('order_authorized', False) is not False):
                        raise ValueError('Invalid role output')
                except Exception:
                    logging.getLogger(__name__).exception('Role failed: %s', role)
                    result = {'agent': role, 'status': 'ERROR',
                              'reasons': ['ROLE_FAILED']}
            results[role] = result
            handoffs.append({'agent': role, 'depends_on': list(dependencies),
                             'status': result['status'], 'failed_dependencies': failed})
            if result['status'] in ('UNKNOWN', 'WAIT', 'ERROR', 'SKIPPED', 'REJECT'):
                follow_up.append({'agent': role, 'status': result['status'],
                                  'reasons': list(result['reasons'])})

        degraded = any(item['status'] in ('ERROR', 'SKIPPED') for item in handoffs)
        return list(results.values()), {
            'status': 'DEGRADED' if degraded else 'REVIEW_COMPLETE',
            'handoffs': handoffs, 'follow_up': follow_up,
            'decision_status': results['final']['status'],
            'order_authorized': False,
        }
