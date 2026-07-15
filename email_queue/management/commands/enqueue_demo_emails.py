from django.core.management.base import BaseCommand, CommandError

from email_queue.services import enqueue_email


class Command(BaseCommand):
    help = "Enqueue a burst of transactional email jobs for a live queue demonstration."

    def add_arguments(self, parser):
        parser.add_argument("--count", type=int, default=500)

    def handle(self, *args, **options):
        del args
        count = options["count"]
        if count < 1:
            raise CommandError("--count must be at least 1")
        for index in range(count):
            enqueue_email(
                recipient=f"demo-{index}@example.com",
                template="order-confirmation",
                payload={"order_id": index},
            )
        self.stdout.write(self.style.SUCCESS(f"Enqueued {count} email jobs."))
