import os
import sys
import json
import glob
import shutil
import subprocess
from pathlib import Path

# Verify third-party dependencies before starting
try:
    from rich.console import Console
    from rich.table import Table
    from rich.panel import Panel
    from rich.prompt import Confirm, Prompt
    from tqdm import tqdm
except ImportError:
    print("Missing required Python packages.")
    print("Please install them by running: pip install rich tqdm")
    sys.exit(1)

console = Console()

def check_system_dependencies():
    """Ensure ffmpeg and ffprobe are installed and available in the system PATH."""
    missing = []
    if not shutil.which('ffmpeg'):
        missing.append('ffmpeg')
    if not shutil.which('ffprobe'):
        missing.append('ffprobe')
    
    if missing:
        console.print(f"[bold red]Error:[/bold red] Missing system dependencies: {', '.join(missing)}")
        console.print("Please install FFmpeg (which includes ffprobe) and ensure it is added to your system PATH.")
        sys.exit(1)

def get_media_info(file_path):
    """
    Extracts metadata tags and duration from a media file using ffprobe.
    Returns a tuple of (tags_dictionary, duration_in_seconds).
    """
    cmd = [
        'ffprobe', '-v', 'quiet', '-print_format', 'json',
        '-show_format', '-show_streams', file_path
    ]
    
    try:
        result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        info = json.loads(result.stdout)
        
        format_info = info.get('format', {})
        tags = format_info.get('tags', {})
        duration = float(format_info.get('duration', 0.0))
        
        return tags, duration
    except Exception:
        return {}, 0.0

def convert_to_wav(input_path, output_path, duration_sec):
    """
    Converts an audio file to a lossless WAV file.
    Hooks into ffmpeg's progress output to update a tqdm progress bar in real time.
    """
    cmd = [
        "ffmpeg", "-y", 
        "-v", "error",            # Only output errors to stderr
        "-nostats",               # Disable standard ffmpeg stats
        "-progress", "pipe:1",    # Send real-time progress info to stdout
        "-i", input_path,
        "-c:a", "pcm_s24le",      # Standard lossless 24-bit PCM WAV codec
        "-f", "wav",
        output_path
    ]
    
    # Run the process with line buffering (bufsize=1) so we can read stdout in real-time
    process = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        bufsize=1
    )
    
    # Configure the tqdm progress bar
    filename = Path(input_path).name
    
    if duration_sec > 0:
        pbar_format = "{desc}: {percentage:3.0f}%|{bar}| {n:.1f}/{total:.1f}s [{elapsed}<{remaining}, {rate_fmt}]"
        ctx_manager = tqdm(total=duration_sec, bar_format=pbar_format, desc=f"Converting {filename}", unit="s", leave=True)
    else:
        # Fallback if duration couldn't be extracted
        ctx_manager = tqdm(desc=f"Converting {filename}", unit="s", leave=True)

    with ctx_manager as pbar:
        prev_time = 0.0
        
        # Read stdout line by line as ffmpeg runs
        for line in process.stdout:
            if "out_time_us=" in line:
                time_str = line.strip().split("=")[1]
                if time_str != "N/A":
                    try:
                        # Convert microseconds to seconds
                        current_time = float(time_str) / 1_000_000.0
                        delta = current_time - prev_time
                        
                        if delta > 0:
                            pbar.update(delta)
                            prev_time = current_time
                    except ValueError:
                        pass
        
        process.wait()
        
        if process.returncode != 0:
            err_msg = process.stderr.read()
            raise RuntimeError(f"FFmpeg conversion failed: {err_msg}")
            
        # Ensure the progress bar maxes out cleanly at 100%
        if duration_sec > 0:
            remaining = duration_sec - prev_time
            if remaining > 0:
                pbar.update(remaining)

def main():
    console.print(Panel.fit(
        "[bold blue]🎵 M4A to Lossless WAV Converter[/bold blue]\n"
        "[cyan]Extracts metadata and converts audio with real-time progress visualization.[/cyan]",
        border_style="blue"
    ))
    
    check_system_dependencies()
    
    # Interactive Prompts
    directory = Prompt.ask("\n[bold]Enter the directory to scan for .m4a files[/bold]", default=".")
    search_path = os.path.join(directory, "*.m4a")
    files = glob.glob(search_path)
    
    if not files:
        console.print(f"[bold yellow]No .m4a files found in '{directory}'.[/bold yellow]")
        sys.exit(0)
        
    # Table to display extracted metadata
    table = Table(title="Extracted Metadata from M4A Files", header_style="bold magenta", expand=True)
    table.add_column("Filename", style="cyan", no_wrap=True)
    table.add_column("Title", style="white")
    table.add_column("Artist", style="green")
    table.add_column("Album", style="yellow")
    table.add_column("Duration", justify="right", style="blue")
    
    media_data = []
    
    # Process metadata using a rich spinner status
    with console.status("[bold green]Analyzing files and extracting metadata...", spinner="dots") as status:
        for f in files:
            tags, duration = get_media_info(f)
            
            title = tags.get('title', tags.get('TITLE', 'Unknown'))
            artist = tags.get('artist', tags.get('ARTIST', 'Unknown'))
            album = tags.get('album', tags.get('ALBUM', 'Unknown'))
            
            media_data.append({
                'input_path': f,
                'title': title,
                'artist': artist,
                'duration': duration,
                'tags': tags
            })
            
            # Format duration for the table
            mins, secs = divmod(duration, 60)
            duration_str = f"{int(mins)}:{int(secs):02d}"
            
            table.add_row(Path(f).name, title, artist, album, duration_str)
            
    console.print(table)
    console.print(f"\nFound [bold]{len(files)}[/bold] file(s).")
    
    save_json = Confirm.ask("Do you want to export the extracted metadata to JSON files?", default=True)
    if not Confirm.ask("Proceed with lossless WAV conversion?", default=True):
        console.print("[bold red]Operation cancelled by user.[/bold red]")
        sys.exit(0)
        
    console.print("\n[bold green]Starting batch conversion...[/bold green]\n")
    
    success_count = 0
    
    for data in media_data:
        in_file = data['input_path']
        base_path = Path(in_file).with_suffix('')
        out_wav = f"{base_path}.wav"
        out_json = f"{base_path}_metadata.json"
        
        try:
            # 1. Export JSON metadata if requested
            if save_json and data['tags']:
                with open(out_json, 'w', encoding='utf-8') as jf:
                    json.dump(data['tags'], jf, indent=4, ensure_ascii=False)
            
            # 2. Convert audio to WAV with live tqdm progress
            convert_to_wav(in_file, out_wav, data['duration'])
            success_count += 1
            
        except Exception as e:
            console.print(f"\n[bold red]Error processing {Path(in_file).name}:[/bold red] {e}")
            
    console.print(f"\n[bold green]🎉 Complete! Successfully converted {success_count} out of {len(files)} file(s).[/bold green]")

if __name__ == '__main__':
    main()