import { Link } from 'react-router-dom';
import { Button } from '@/components/ui/button';
import { PageHeading } from '@/components/PageHeading';

export function AdminIsLocal() {
  return (
    <>
      <PageHeading
        eyebrow="LOCAL ONLY"
        title="Administration is local"
        description="Experiments are managed from a private console on the owner's machine. This public site is read-only and has no sign-in."
      />
      <Button asChild>
        <Link to="/">Back to overview</Link>
      </Button>
    </>
  );
}
