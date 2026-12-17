// Use a unique name in the chosen folder. Never open a user-selected file for writing.
export async function writeNew(folder, name, blob, beforeCommit) {
  try {
    await folder.getFileHandle(name);
    throw new Error('同名文件已存在，未覆盖。');
  } catch (error) {
    if (error.name !== 'NotFoundError') throw error;
  }
  const file = await folder.getFileHandle(name, { create: true });
  const stream = await file.createWritable();
  try {
    await stream.write(blob);
    if (beforeCommit) await beforeCommit();
    await stream.close();
  } catch (error) {
    await stream.abort().catch(() => {});
    throw error;
  }
  return file.getFile();
}
