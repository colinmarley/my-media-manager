'use client';

import React, { useCallback, useEffect, useState } from 'react';
import Link from 'next/link';
import { Alert, Box, Button, Chip, Step, StepButton, Stepper } from '@mui/material';
import { CONNECTIONS_PANEL_HREF } from '@/service/system/SystemStatusService';
import { PageContainer, PageHeader } from '@/components/ui/PageHeader';
import { PAGE_PURPOSE } from '@/components/shell/navConfig';
import PageHelp from '@/components/help/PageHelp';
import { DiscRipperService } from '@/service/disc-ripper/DiscRipperService';
import type {
  DiscScanInfo, DiscTitle, RipJob, StartJobRequest, StoredRip,
} from '@/types/disc-ripper/DiscRipper.type';
import DiscScanStep from './_components/DiscScanStep';
import ConfigureStep from './_components/ConfigureStep';
import MonitorStep from './_components/MonitorStep';
import ResultsStep from './_components/ResultsStep';
import RipNextList from './_components/RipNextList';
import { RIPPER_UNREACHABLE_MESSAGE, ripperErrorMessage } from './_components/discRipperUtils';
import { useNotify } from '@/context/NotificationContext';

const STEPS = ['Read disc', 'Configure', 'Monitor', 'Results'];

export default function DiscRipperPage() {
  const [activeStep, setActiveStep] = useState(0);
  const [titles, setTitles] = useState<DiscTitle[]>([]);
  // The stored scan the titles came from: sent with the job so it is tied to this exact disc.
  const [scanInfo, setScanInfo] = useState<DiscScanInfo | null>(null);
  // Earlier rips of the disc in the drive (matched by fingerprint in the library).
  const [previousRips, setPreviousRips] = useState<StoredRip[]>([]);
  const [scanError, setScanError] = useState('');
  const [jobs, setJobs] = useState<RipJob[]>([]);
  const [jobsError, setJobsError] = useState('');
  const [submitError, setSubmitError] = useState('');
  const [resultsJobId, setResultsJobId] = useState<string | null>(null);
  const [queuedJobIds, setQueuedJobIds] = useState<Set<string>>(new Set());
  const notify = useNotify();

  const loadJobs = useCallback(async () => {
    try {
      const j = await DiscRipperService.listJobs();
      setJobs(j);
      setJobsError('');
    } catch (e: unknown) {
      setJobsError(ripperErrorMessage(e, RIPPER_UNREACHABLE_MESSAGE));
    }
  }, []);

  useEffect(() => {
    loadJobs();
    const interval = setInterval(loadJobs, 5000);
    return () => clearInterval(interval);
  }, [loadJobs]);

  const handleStart = async (req: StartJobRequest) => {
    setSubmitError('');
    try {
      await DiscRipperService.startJob(req);
      await loadJobs();
      setActiveStep(2);
    } catch (e: unknown) {
      setSubmitError(ripperErrorMessage(e, 'Failed to start job'));
    }
  };

  const handleRetry = async (jobId: string) => {
    await loadJobs();
    setActiveStep(2);
  };

  const activeJobs = jobs.filter((j) =>
    ['queued', 'ripping', 'delivering'].includes(j.status)
  );

  return (
    <PageContainer>
      <PageHeader
        title="Rip a disc"
        subtitle={PAGE_PURPOSE.rip}
        actions={activeJobs.length > 0 ? <Chip label={`${activeJobs.length} active`} size="small" color="info" /> : undefined}
      />
      <PageHelp page="rip" />

      {jobsError && (
        <Alert
          severity="warning"
          sx={{ mb: 2 }}
          action={(
            <Button component={Link} href={CONNECTIONS_PANEL_HREF} color="inherit" size="small">
              Check connections
            </Button>
          )}
        >
          {jobsError}
        </Alert>
      )}

      <RipNextList />

      {/* On a phone the four steps are wider than the screen: scroll the steps, not the page. */}
      <Stepper nonLinear activeStep={activeStep} sx={{ mb: 4, overflowX: 'auto', pb: 0.5 }}>
        {STEPS.map((label, i) => (
          <Step
            key={label}
            completed={
              (i === 0 && titles.length > 0) ||
              (i === 2 && jobs.length > 0) ||
              (i === 3 && resultsJobId != null && queuedJobIds.has(resultsJobId))
            }
          >
            <StepButton
              onClick={() => setActiveStep(i)}
              disabled={i === 1 && titles.length === 0}
            >
              {label}
              {i === 2 && activeJobs.length > 0 && (
                <Chip label={activeJobs.length} size="small" color="info" sx={{ ml: 0.5 }} />
              )}
            </StepButton>
          </Step>
        ))}
      </Stepper>

      {activeStep === 0 && (
        <DiscScanStep
          titles={titles}
          setTitles={setTitles}
          scanError={scanError}
          setScanError={setScanError}
          scanInfo={scanInfo}
          previousRips={previousRips}
          onScanned={setScanInfo}
          onPreviousRips={setPreviousRips}
          onContinue={() => setActiveStep(1)}
        />
      )}

      {activeStep === 1 && (
        <Box>
          {submitError && <Alert severity="error" sx={{ mb: 2 }}>{submitError}</Alert>}
          <ConfigureStep
            titles={titles}
            scanId={scanInfo?.scan_id}
            discInfo={scanInfo}
            suggestedDiscId={previousRips.find((rip) => rip.discId)?.discId ?? undefined}
            onSubmit={handleStart}
          />
        </Box>
      )}

      {activeStep === 2 && (
        <MonitorStep
          jobs={jobs}
          serviceError={jobsError}
          onRefresh={loadJobs}
          onViewResults={(id) => { setResultsJobId(id); setActiveStep(3); }}
          onRetry={handleRetry}
        />
      )}

      {activeStep === 3 && (
        <ResultsStep
          jobs={jobs}
          selectedJobId={resultsJobId}
          onSelectJob={setResultsJobId}
          onQueued={(id) => setQueuedJobIds((prev) => new Set(prev).add(id))}
          onRetry={async (id) => {
            try {
              await DiscRipperService.retryJob(id);
            } catch (e: unknown) {
              notify(`The rip could not be started again: ${ripperErrorMessage(e, 'the ripper did not answer.')}`, 'error');
              return;
            }
            await loadJobs();
            setResultsJobId(id);
            setActiveStep(2);
          }}
        />
      )}
    </PageContainer>
  );
}
